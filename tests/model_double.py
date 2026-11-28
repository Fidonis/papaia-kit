"""The kit test model (``testing/pruefmodell/``) on free loopback ports, for tests."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_MODEL_DIR = REPO_ROOT / "testing" / "pruefmodell"
TEST_MODEL_SCRIPT = TEST_MODEL_DIR / "pruefmodell.py"
MODULE_KEY = "module-key-flow-5f1c9a77e2"  # synthetic placeholder, never a real key


def load_test_model_module() -> ModuleType:
    """``testing/pruefmodell/pruefmodell.py``, a container entry point, not a package."""
    spec = importlib.util.spec_from_file_location("kit_test_model", TEST_MODEL_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up by name while the module executes.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@dataclass(frozen=True)
class Running:
    url: str  # base URL of the chat completions interface (``.../v1`` is below it)
    control: str  # base URL of the control interface


@contextmanager
def running_test_model(**options: Any) -> Iterator[Running]:
    """The test model on two free loopback ports; ``options`` go to ``build_servers``."""
    module = load_test_model_module()
    api, control = module.build_servers("127.0.0.1", 0, "127.0.0.1", 0, **options)
    threads = [
        threading.Thread(target=s.serve_forever, args=(0.05,), daemon=True) for s in (api, control)
    ]
    for thread in threads:
        thread.start()
    try:
        yield Running(_base(api), _base(control))
    finally:
        for server in (api, control):
            server.shutdown()
            server.server_close()


def _base(server: Any) -> str:
    host, port = server.server_address[:2]
    return f"http://{host}:{port}"


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str]
    raw: bytes

    def json(self) -> Any:
        return json.loads(self.raw)


def call(
    url: str,
    *,
    method: str = "GET",
    body: object = None,
    raw: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 10.0,
) -> Answer:
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    sent = {"Content-Type": "application/json", **(headers or {})}
    request = urllib.request.Request(url, data=data, method=method, headers=sent)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return Answer(response.status, dict(response.headers), response.read())
    except urllib.error.HTTPError as error:
        return Answer(error.code, dict(error.headers), error.read())


def chat(running: Running, body: Mapping[str, Any], **kwargs: Any) -> Answer:
    headers = {"Authorization": f"Bearer {MODULE_KEY}", **kwargs.pop("headers", {})}
    return call(
        f"{running.url}/v1/chat/completions", method="POST", body=body, headers=headers, **kwargs
    )


def recording(running: Running) -> list[dict[str, Any]]:
    answer = call(f"{running.control}/recording")
    assert answer.status == 200, answer.raw
    return [json.loads(line) for line in answer.raw.decode().splitlines() if line]
