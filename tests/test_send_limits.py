"""SendSurely's reply timeout and send limit, and Ask passing them on. No server: the connected client is faked."""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

import LlmClient.LlmLib as L


class FakeStream:
    """A connected client. send_receive answers from the ``answer_on``-th send on; before that it never replies."""
    def __init__(self, answer_on=None):
        self.answer_on, self.sent = answer_on, 0

    async def send_receive(self, message):
        self.sent += 1
        if self.answer_on is not None and self.sent >= self.answer_on:
            return L.SimpleMessage(mtype="reply", payload=b"")
        await asyncio.Event().wait()


def fast_sleep(*_a, **_k):
    async def _s(): pass
    return _s()


def client_on(stream):
    """An LlmClient on the fake stream; connect() is counted instead of opening a connection."""
    c = L.LlmClient(connection=None)
    c.client, c.reconnects = stream, 0

    async def connect():
        c.reconnects += 1
    c.connect = connect
    return c


class SendLimitTests(unittest.TestCase):
    def send(self, c, **kw):
        with mock.patch.object(L.asyncio, "sleep", fast_sleep):
            return asyncio.run(c.SendSurely(L.SimpleMessage(mtype="ask", payload=b""), False, **kw))

    def test_one_send_raises_the_timeout_after_reconnecting(self):
        stream = FakeStream()
        c = client_on(stream)
        with self.assertRaises(asyncio.TimeoutError):
            self.send(c, timeout=0.01, max_sends=1)
        self.assertEqual((stream.sent, c.reconnects), (1, 1))

    def test_send_limit_counts_sends(self):
        stream = FakeStream()
        c = client_on(stream)
        with self.assertRaises(asyncio.TimeoutError):
            self.send(c, timeout=0.01, max_sends=3)
        self.assertEqual((stream.sent, c.reconnects), (3, 3))

    def test_without_a_limit_it_sends_until_a_reply_arrives(self):
        stream = FakeStream(answer_on=4)
        c = client_on(stream)
        self.assertIsNone(self.send(c, timeout=0.01))
        self.assertEqual((stream.sent, c.reconnects), (4, 3))

    def test_a_reply_inside_the_timeout_is_returned_without_reconnecting(self):
        stream = FakeStream(answer_on=1)
        c = client_on(stream)
        self.assertIsNone(self.send(c, timeout=5, max_sends=1))
        self.assertEqual((stream.sent, c.reconnects), (1, 0))

    def test_ask_passes_both_on_and_does_not_cache_a_failure(self):
        c, seen = client_on(FakeStream()), {}

        async def send_surely(message, expect_llmoutput, timeout=300, max_sends=None):
            seen.update(timeout=timeout, max_sends=max_sends)
            raise asyncio.TimeoutError()
        c.SendSurely = send_surely
        chat = mock.Mock()
        chat.to_dict.return_value = {"model": "m"}
        with tempfile.TemporaryDirectory() as cache, mock.patch.dict(os.environ, {"LLM_CACHE": cache}):
            with self.assertRaises(asyncio.TimeoutError):
                asyncio.run(c.Ask(chat, tags=["t"], timeout=900, max_sends=1))
            self.assertEqual(os.listdir(cache), [])
        self.assertEqual(seen, {"timeout": 900, "max_sends": 1})


if __name__ == "__main__":
    unittest.main()
