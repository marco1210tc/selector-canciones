import argparse
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from services.program_pptx.bridge import (
    PPTX_MIME,
    VIEW,
    VIEW_FILES,
    ProgramAPI,
    create_service,
    open_program_window,
    reply,
)


def run_browser(service, port: int, launch: bool):
    api = ProgramAPI(service)
    operations = {
        "/api/bootstrap": (0, api.bootstrap),
        "/api/list_songs": (0, api.list_songs),
        "/api/find_passage": (1, api.find_passage),
        "/api/save_recurring": (1, api.save_recurring),
        "/api/generate": (1, lambda draft: reply(lambda: service.build(draft))),
    }

    class DemoHandler(BaseHTTPRequestHandler):
        def send_data(self, data, mime, filename=None):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(data)

        def request_path(self):
            port = self.server.server_port
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                self.send_error(403)
                return ""
            return urlsplit(self.path).path

        def do_GET(self):
            path = self.request_path()
            if not path:
                return
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/demo/")
                self.end_headers()
                return
            name = path.removeprefix("/demo/") or "index.html"
            if not path.startswith("/demo/") or name not in VIEW_FILES:
                self.send_error(404)
                return
            self.send_data((VIEW / name).read_bytes(), VIEW_FILES[name])

        def do_POST(self):
            path = self.request_path()
            if not path:
                return
            if path not in operations:
                self.send_error(404)
                return
            if self.headers.get_content_type() != "application/json":
                self.send_error(415)
                return
            arg_count, operation = operations[path]
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 80_000:
                    raise ValueError
                args = json.loads(self.rfile.read(length))
                if not isinstance(args, list) or len(args) != arg_count:
                    raise ValueError
            except (ValueError, UnicodeError):
                self.send_error(400)
                return
            result = operation(*args)
            if path == "/api/generate" and result["ok"]:
                filename, data = result["data"]
                self.send_data(data, PPTX_MIME, filename)
                return
            self.send_data(json.dumps(result, ensure_ascii=False).encode("utf-8"),
                           "application/json; charset=utf-8")

    with ThreadingHTTPServer(("127.0.0.1", port), DemoHandler) as server:
        url = f"http://127.0.0.1:{server.server_port}/demo/"
        print(f"Generador de programas disponible en {url}", flush=True)
        if launch:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(description="Abre el generador de programas con el banco de ejemplo.")
    parser.add_argument("--desktop", action="store_true", help="Abre una ventana de pywebview.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="Imprime la URL en la terminal.")
    parser.add_argument("--recurring-file", type=Path, help="Ubicación del archivo de datos recurrentes.")
    args = parser.parse_args()
    service = create_service(demo=True, recurring_file=args.recurring_file)
    if args.desktop:
        import webview

        open_program_window(service)
        webview.start()
    else:
        run_browser(service, args.port, not args.no_open)


if __name__ == "__main__":
    main()
