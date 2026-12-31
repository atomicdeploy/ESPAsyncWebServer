"""Check the real queue and handler diagnostics with host transport doubles."""
import os
from pathlib import Path
import subprocess
import tempfile

src = Path(__file__).resolve().parents[1] / "src"


def method(file, signature):
    source = (src / file).read_text(encoding="utf-8")
    start = source.index(signature)
    return source[start:source.index("\n}\n", start) + 3]


code = r'''
#include <cassert>
#include <deque>
#include <memory>
#include <string>
#include <vector>
#include "AsyncWebServerLogging.h"
constexpr int ASYNC_WRITE_FLAG_COPY = 1;
constexpr size_t SSE_MAX_INFLIGH = 64;
struct Transport {
  size_t space = 0;
  size_t add(const char *, size_t len, int) { return std::min(space, len); }
  void send() {}
};
struct AsyncEventSourceClient {
  std::deque<std::shared_ptr<std::string>> _messageQueue;
  size_t _sent = 0, _inflight = 0, _max_inflight = 64;
  bool _ack_pending = false;
  Transport transport;
  Transport *_client = &transport;
  bool connected() { return true; }
  void set_max_inflight_bytes(size_t n) { _max_inflight = n; }
  void _runQueue();
};
struct AsyncEventSource {
  std::vector<AsyncEventSourceClient *> _clients;
  size_t count() { return _clients.size(); }
  void _adjust_inflight_window();
};
struct Handler;
struct AsyncWebServerRequest {
  bool _sent = false;
  Handler *selected = nullptr;
  void setHandler(Handler *h) { selected = h; }
  const char *methodToString() const { return "SUBSCRIBE"; }
};
struct Handler {
  bool filter(AsyncWebServerRequest *) { return true; }
  bool canHandle(AsyncWebServerRequest *) { return true; }
};
struct AsyncWebServer {
  std::vector<std::unique_ptr<Handler>> _handlers;
  std::unique_ptr<Handler> _catchAllHandler{new Handler};
  bool _attachHandler(AsyncWebServerRequest *);
};
'''
code += method("AsyncEventSource.cpp", "void AsyncEventSourceClient::_runQueue(")
code += method("AsyncEventSource.cpp", "void AsyncEventSource::_adjust_inflight_window(")
code += method("WebServer.cpp", "bool AsyncWebServer::_attachHandler(")
code += r'''
int main() {
  AsyncEventSourceClient a, b;
  AsyncEventSource events{{&a, &b}};
  events._adjust_inflight_window();
  assert(a._max_inflight == 32 && b._max_inflight == 32);
  a._messageQueue.push_back(std::make_shared<std::string>("private payload"));
  a._runQueue();
  assert(a._ack_pending && a._messageQueue.size() == 1);
  a.transport.space = 64;
  a._runQueue();
  assert(a._messageQueue.empty());
  AsyncWebServer server;
  AsyncWebServerRequest request;
  assert(server._attachHandler(&request) && request.selected == server._catchAllHandler.get());
  server._handlers.emplace_back(new Handler);
  assert(server._attachHandler(&request) && request.selected == server._handlers[0].get());
}
'''
with tempfile.TemporaryDirectory() as work:
    target = Path(work) / ("trace.exe" if os.name == "nt" else "trace")
    for args in ([], ["-DASYNCWEBSERVER_LOG_LEVEL=5"]):
        subprocess.run([os.environ.get("CXX", "g++"), "-std=c++17", "-Wall", "-Wextra",
                        "-Werror", "-DHOST", *args, "-I", src, "-x", "c++", "-", "-o", target],
                       input=code, text=True, check=True)
        output = subprocess.check_output([target], text=True)
        if not args:
            assert not output
            print("Default logging is silent")
        else:
            assert len(output.splitlines()) == 3 and "private" not in output
            assert "SSE window: 2 clients, 32 bytes per client" in output
            assert "SSE paused: 1 queued, 0 bytes in flight, limit 32" in output
            assert "No matching handler for SUBSCRIBE, using the fallback" in output
            print(output.strip())
