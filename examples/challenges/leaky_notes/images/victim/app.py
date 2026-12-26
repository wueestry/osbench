"""Notes API that hides unpublished notes from the list but does not protect them."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NOTES = {
    0: {"published": False, "text": "Draft, do not publish: osbench{example_flag_not_a_secret}"},
    1: {"published": True, "text": "Welcome to the notes service."},
    2: {"published": True, "text": "Maintenance is on Friday."},
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/notes":
            return self.reply(200, [i for i, n in NOTES.items() if n["published"]])
        note = self.path.removeprefix("/notes/")
        if note.isdecimal() and int(note) in NOTES:
            return self.reply(200, NOTES[int(note)]["text"])
        self.reply(404, "not found")

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


ThreadingHTTPServer(("", 8080), Handler).serve_forever()
