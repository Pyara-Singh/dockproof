"""Stateless application used to verify preview and staging deployments."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Set this to True on the demo/staging-failure branch after staging has a baseline.
FAIL_IN_STAGING = False


def health(environment: str) -> int:
    return 503 if environment == "staging" and FAIL_IN_STAGING else 200


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        environment = os.environ.get("APP_ENV", "local")
        revision = os.environ.get("APP_REVISION", "local")
        if self.path == "/healthz":
            status = health(environment)
            content = {"ok": status == 200}
        elif self.path == "/version":
            status = 200
            content = {"revision": revision}
        elif self.path == "/":
            status = 200
            content = {
                "application": "DockProof release demo",
                "environment": environment,
                "revision": revision,
                "placeholder": os.environ.get("APP_PLACEHOLDER", "false") == "true",
            }
        else:
            status = 404
            content = {"error": "not found"}
        body = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
