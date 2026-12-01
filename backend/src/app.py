from typing import Optional, Any
import logging
import platform
import signal
from argparse import ArgumentParser
import sys
import os
import sqlite3
from threading import Lock
from uuid import UUID
import re

logger = logging.getLogger(__name__)

from .archive_job import ArchiveJob
from .request_manager import RequestManager
from .paths import BASE_DIR, DB_PATH
from flask import Flask, jsonify, Response, request, send_file


def _setup_die_with_parent(ppid: int | None):
    if ppid is None:
        logger.warn(
            "Using `die_with_parent=True` without `ppid` is subject to "
            "race conditions."
        )

    system = platform.system()
    if system == "Linux":
        from .platforms import linux

        linux.die_with_parent(signal.SIGTERM, ppid)
    else:
        logger.warn(
            'The os "%s" does not support `die_with_parent=True`.', system
        )


def create_app(
    die_with_parent: Optional[bool] = False,
    ppid: Optional[int] = None,
    log_level: int = logging.WARN,
) -> Flask:
    """Create an return a WSGI object to start the server with.

    Arguments:
    die_with_parent -- arrange for the server to be killed when its parent
                       process exits
    ppid -- The PID of the process that started this process. This is
            necessary to avoid a race condition when using `die_with_parent`.
    log_level -- detail level for the logger (one of the logging.* constants)

    Returns: the WSGI object
    """
    logging.basicConfig(level=log_level)

    if die_with_parent:
        _setup_die_with_parent(ppid)

    app = Flask(__name__)
    app.logger.setLevel(log_level)

    schema = os.path.join(os.path.dirname(__file__), "./../db/001_init.sql")
    os.makedirs(BASE_DIR, exist_ok=True)
    with sqlite3.connect(DB_PATH) as db:
        with open(schema, "r") as sql_script:
            db.executescript(sql_script.read())

    @app.route("/health")
    def health():
        return jsonify({"status": "ok"}), 200

    archive_jobs: dict[UUID, ArchiveJob] = {}
    archive_jobs_lock = Lock()

    @app.route("/snapshots/create", methods=["POST"])
    def create_snapshot():
        payload = request.get_json(silent=True)
        job_id = payload.get("job_id") if isinstance(payload, dict) else None
        if job_id is None:
            with RequestManager(DB_PATH) as manager:
                resp = manager.create_snapshot(request)
            return jsonify(resp[0]), resp[1]

        try:
            job_id = UUID(job_id) if isinstance(job_id, str) else None
        except ValueError:
            job_id = None
        if job_id is None:
            return jsonify(message="Expected a UUID for job_id."), 400

        job = ArchiveJob()
        with archive_jobs_lock:
            if job_id in archive_jobs:
                return jsonify(message="This archive job ID is already active."), 400
            archive_jobs[job_id] = job
        try:
            with RequestManager(DB_PATH) as manager:
                resp = manager.create_snapshot(request, job=job)
            return jsonify(resp[0]), resp[1]
        finally:
            with archive_jobs_lock:
                del archive_jobs[job_id]

    @app.route("/snapshots/jobs/<uuid:job_id>/cancel", methods=["POST"])
    def cancel_archive(job_id):
        with archive_jobs_lock:
            job = archive_jobs.get(job_id)
        if job is None or not job.cancel():
            return jsonify(message="Archive job is no longer active."), 404
        return "", 202

    @app.route("/snapshots/delete", methods=["POST"])
    def delete_snapshots():
        with RequestManager(DB_PATH) as manager:
            resp = manager.delete_snapshots(request)
        return jsonify(resp[0]), resp[1]

    @app.route("/snapshots/archive", methods=["POST"])
    def archive_snapshots():
        with RequestManager(DB_PATH) as manager:
            resp = manager.export_archive(request)
            status = resp[1]
            if status != 200:
                return jsonify(resp[0]), status
            tmp_archive = resp[0]["res"]
            archived = resp[0]["option"]
            constructed_name = f"archive_{archived}.zip"
            response = send_file(
                # Not using keywords because it breaks for attachement_name (4th) and filename_or_fp (1st)
                tmp_archive,
                "application/zip",
                True,
                constructed_name,
            )
            response.call_on_close(tmp_archive.close)
        return response, 200 


    @app.route("/snapshots/<string:snapshot_id>", methods=["GET", "DELETE"])
    def snapshot_view(snapshot_id: str):
        with RequestManager(DB_PATH) as manager:
            if request.method == "GET":
                resp = manager.get_snapshot(snapshot_id)
            if request.method == "DELETE":
                resp = manager.delete_snapshot(snapshot_id)
        return jsonify(resp[0]), resp[1]

    @app.route("/files/<string:file_id>", methods=["GET"])
    def get_file_info(file_id: str):
        with RequestManager(DB_PATH) as manager:
            resp = manager.get_file_info(file_id)
        return jsonify(resp[0]), resp[1]

    @app.route("/files/<string:file_id>/data", methods=["GET"])
    def get_file(file_id: str):
        with RequestManager(DB_PATH) as manager:
            resp = manager.get_file(file_id)
        if resp[1] != 200:
            return jsonify(resp[0]), resp[1]
        data = resp[0]
        return Response(
            data["body"],
            status=data["status"],
            content_type=data["content_type"],
        )

    @app.route("/data/<string:snapshot_id>/<path:url_path>", methods=["GET"])
    def file_by_url(snapshot_id: str, url_path: str):
        with RequestManager(DB_PATH) as manager:
            resp = manager.get_file_by_url(snapshot_id, url_path, request)

        if resp[1] != 200:
            return jsonify(resp[0]), resp[1]
        data = resp[0]
        response = Response(
            data["body"],
            status=data["status"],
            content_type=data["content_type"],
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self' data: blob:; script-src 'none'; "
            "style-src 'self' 'unsafe-inline' data:; connect-src 'none'; "
            "base-uri 'none'; form-action 'none'"
        )
        return response

    @app.route("/search/snapshots", methods=["QUERY"])
    def query_snapshots():
        with RequestManager(DB_PATH) as manager:
            resp = manager.query_snapshots(request)
        if resp[1] != 200:
            return jsonify(resp[0]), resp[1]
        data = resp[0]
        return jsonify(data["content"]), resp[1]

    @app.route("/search/files", methods=["QUERY"])
    def query_files():
        with RequestManager(DB_PATH) as manager:
            resp = manager.query_files(request)
        if resp[1] != 200:
            return jsonify(resp[0]), resp[1]
        data = resp[0]
        return jsonify(data["content"]), resp[1]

    @app.route("/statistics", methods=["QUERY"])
    def query_statistics():
        with RequestManager(DB_PATH) as manager:
            resp = manager.query_statistics(request)
        return jsonify(resp[0]), resp[1]

    @app.route("/statistics/limits", methods=["GET"])
    def get_limits():
        with RequestManager(DB_PATH) as manager:
            resp = manager.get_limits()
        return jsonify(resp[0]), resp[1]

    @app.route("/bookmarks/create", methods=["POST"])
    def create_bookmark():
        with RequestManager(DB_PATH) as manager:
            resp = manager.create_bookmark(request)
        return jsonify(resp[0]), resp[1]

    @app.route("/search/bookmarks", methods=["QUERY"])
    def query_bookmarks():
        with RequestManager(DB_PATH) as manager:
            resp = manager.query_bookmarks(request)
        return jsonify(resp[0]), resp[1]

    @app.route(
        "/bookmarks/<string:bookmark_id>", methods=["GET", "POST", "DELETE"]
    )
    def delete_bookmark(bookmark_id: str):
        with RequestManager(DB_PATH) as manager:
            if request.method == "GET":
                resp = manager.get_bookmark_info(bookmark_id)
            elif request.method == "POST":
                resp = manager.edit_bookmark(bookmark_id, request)
            elif request.method == "DELETE":
                resp = manager.delete_bookmark(bookmark_id)
        return jsonify(resp[0]), resp[1]

    return app


def _handle_options() -> dict[str, Any]:
    """Parse command line arguments."""
    parser = ArgumentParser(
        description="Run the Webber backend with a development flask server."
    )
    parser.add_argument(
        "--die-with-parent",
        help="terminate this process when its parent exits",
        action="store_true",
    )
    parser.add_argument(
        "--ppid",
        help="the PID of the process that started this one",
        type=int,
    )
    parser.add_argument(
        "--log-level",
        help="set the logger detail level",
        choices=["debug", "info", "warning", "error", "critical"],
        type=str.lower,
        default="warning",
    )

    parser.add_argument(
        "--production",
        help="use the production web server waitress",
        action="store_true",
    )
    parser.add_argument(
        "--host",
        help="set the address to bind to",
        default="127.0.0.1",
    )
    parser.add_argument(
        "--port",
        help="set the server port",
        type=int,
        default=3000,
    )
    parser.add_argument(
        "--unix-socket",
        help="set the POSIX socket path to listen on",
        default=None,
    )

    parser.add_argument(
        "--debug",
        help="enable Flask debug mode",
        action="store_true",
        default=False,
    )

    result = parser.parse_args()

    if os.name != "posix" and result.unix_socket is not None:
        logger.critical("Cannot bind to a POSIX socket on this platform")
        sys.exit(1)
    elif result.debug and result.production:
        logger.critical("Cannot specify both --production and --debug")
        sys.exit(1)

    return {
        "production": result.production,
        "debug": result.debug,
        "listen": {
            "host": result.host,
            "port": result.port,
            "unix_socket": result.unix_socket,
        },
        "app": {
            "die_with_parent": result.die_with_parent,
            "ppid": result.ppid,
            "log_level": getattr(logging, result.log_level.upper()),
        },
    }


def _start_waitress(
    app: Flask,
    host: str | None,
    port: int,
    unix_socket: str | None,
):
    from waitress import serve  # type: ignore[import-untyped]

    if unix_socket is not None:
        serve(app, unix_socket=unix_socket)
    else:
        serve(app, host=host, port=port)


def _start_flask(
    app: Flask,
    debug: bool,
    host: str | None,
    port: int,
    unix_socket: str | None,
):
    if unix_socket is not None:
        app.run(host=f"unix://{host}", debug=debug)
    else:
        app.run(host=host, port=port, debug=debug)


def main():
    """Main entrypoint."""
    opts = _handle_options()
    app = create_app(**opts["app"])
    if opts["production"]:
        _start_waitress(app, **opts["listen"])
    else:
        _start_flask(app, opts["debug"], **opts["listen"])


if __name__ == "__main__":
    main()
