"""Fake Anthropic client for offline tests. No network, no API key, no cost.

The fake supports both `client.messages` and `client.beta.messages`, and both
`.stream(...)` and `.create(...)`, so the same tests run against the code
before and after the model upgrade.
"""
from types import SimpleNamespace


def text_block(text):
    return SimpleNamespace(type="text", text=text)


def thinking_block():
    # Newer models return thinking blocks first; their text is empty by default.
    return SimpleNamespace(type="thinking", thinking="", signature="sig")


def make_response(blocks=None, stop_reason="end_turn", model="fake-model"):
    return SimpleNamespace(
        content=list(blocks or []),
        stop_reason=stop_reason,
        stop_details=None,
        model=model,
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=10,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
        ),
    )


class FakeStream:
    def __init__(self, chunks, final):
        self._chunks = chunks
        self._final = final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        for chunk in self._chunks:
            yield chunk

    def get_final_message(self):
        return self._final


class FakeMessages:
    """Records every call. Configure what it returns via the attributes."""

    def __init__(self):
        self.calls = []            # list of (method_name, kwargs)
        self.stream_chunks = []    # text chunks yielded by .stream()
        self.stream_stop_reason = "end_turn"
        self.response = make_response([text_block("ok")])  # returned by .create()
        self.raise_exc = None      # exception raised by .stream() / .create()

    def stream(self, **kwargs):
        self.calls.append(("stream", kwargs))
        if self.raise_exc is not None:
            raise self.raise_exc
        final = make_response(
            [text_block("".join(self.stream_chunks))],
            stop_reason=self.stream_stop_reason,
        )
        return FakeStream(self.stream_chunks, final)

    def create(self, **kwargs):
        self.calls.append(("create", kwargs))
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.response

    @property
    def last_kwargs(self):
        return self.calls[-1][1]


class FakeClient:
    def __init__(self):
        self.messages = FakeMessages()
        # Same recorder for the beta namespace, so tests do not care which is used.
        self.beta = SimpleNamespace(messages=self.messages)


class FakeAPIError(Exception):
    """Shaped like anthropic.APIStatusError: has .status_code and .message."""

    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def make_engine(client):
    """Build a game_api.NarrativeEngine without touching the network or DB."""
    import game_api

    engine = object.__new__(game_api.NarrativeEngine)
    engine.game_state = None
    engine.messages = []
    engine.system_prompt = "SYSTEM PROMPT FOR TESTS"
    engine.client = client
    return engine


def drain(generator):
    """Run a generator to the end. Returns (list_of_yielded_messages, return_value)."""
    yielded = []
    while True:
        try:
            yielded.append(next(generator))
        except StopIteration as stop:
            return yielded, stop.value


def chunk_text(messages):
    """Join the text of all narrative_chunk messages."""
    return "".join(
        m["data"].get("text", "") for m in messages if m["type"] == "narrative_chunk"
    )
