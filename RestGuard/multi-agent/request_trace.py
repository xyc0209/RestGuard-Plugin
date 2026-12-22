"""Minimal request correlation without logging source code or credentials."""

import os
import uuid
from flask import g, request


def init_trace(app, service):
    @app.before_request
    def begin_request():
        g.restguard_request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex

    @app.after_request
    def end_request(response):
        response.headers["X-Request-ID"] = g.restguard_request_id
        print(f"request_id={g.restguard_request_id} service={service} pid={os.getpid()} "
              f"path={request.path} status={response.status_code}", flush=True)
        return response
