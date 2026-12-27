"""The settings say Deban's AI connection uses no proxy; this is what makes that true."""
import pathlib
import tempfile
import unittest

from test_data_layer import run


class ProxyTests(unittest.TestCase):
    def test_a_request_to_the_ai_service_ignores_the_proxy_settings(self):
        with tempfile.TemporaryDirectory() as data_dir:
            out = run("""
import json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

seen = {"proxy": 0, "service": 0}

def serve(name):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            seen[name] += 1
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"

proxy, service = serve("proxy"), serve("service")
for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ[name] = proxy
os.environ["NO_PROXY"] = os.environ["no_proxy"] = ""
from app.pipeline import pipeline
pipeline.llm.test({"provider": "compatible", "model": "m", "base_url": service + "/v1", "api_key": ""})
print(json.dumps(seen))
""", pathlib.Path(data_dir))
        self.assertEqual(out, {"proxy": 0, "service": 1})


if __name__ == "__main__":
    unittest.main()
