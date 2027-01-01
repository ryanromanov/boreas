"""A minimal language server: `boreas lsp` speaks LSP over stdin/stdout and reports the
errors and warnings `boreas check` finds as diagnostics, whenever a document is opened or changed. It also
completes names (see completion.py) and formats documents (see formatter.py)."""
import json
import os
import sys
from .files import Files
from .lexer import LangError

PARSE_ERROR, METHOD_NOT_FOUND, INVALID_REQUEST, INVALID_PARAMS = -32700, -32601, -32600, -32602
ERROR, WARNING = 1, 2              # LSP: DiagnosticSeverity
REQUEST_FAILED = -32803            # LSP: the request was valid but couldn't be carried out


def path_of(uri):
    """The path of a `file:` URI; None for a document that is not a file (yet)."""
    from urllib.parse import unquote, urlparse
    parts = urlparse(uri)
    return unquote(parts.path) if parts.scheme == "file" else None


def diagnostics(src, path=None, read=None):
    """The LSP diagnostics for a document, [] when it is clean. A range covers the name or
    symbol the mistake is about; if it does not say, it runs from the mistake's column to the end of its line, or
    covers the line if there is no column. `path`: its file, beside which the other files of the program
    are found; `read(path)` gives their text."""
    from .cli import check_source
    lines = src.split("\n")
    found = []
    errors, warnings = check_source(src, path, read)
    for severity, (line, col, msg, length) in [(ERROR, e) for e in errors] + [(WARNING, w) for w in warnings]:
        row = min(max((line or 1) - 1, 0), len(lines) - 1)
        text = lines[row].rstrip("\r")
        start = (col or 1) - 1
        if start >= len(text):            # at the line's end: underline its last character
            start = max(len(text) - 1, 0)
        end = start + length if length else len(text)
        found.append({"range": {"start": {"line": row, "character": start},
                                "end": {"line": row, "character": end}},
                      "severity": severity, "source": "boreas", "message": msg})
    return found


class Server:
    def __init__(self, inp, out):
        self.inp, self.out = inp, out
        self.docs = {}                    # uri -> text
        self.shutting_down = False

    # --- transport ---------------------------------------------------------
    def read_message(self):
        """The next JSON message, or None at end of input."""
        length = None
        while True:
            line = self.inp.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                if length is None:
                    continue
                break
            name, _, value = line.partition(b":")
            if name.lower() == b"content-length":
                length = int(value)
        body = self.inp.read(length)
        if len(body) < length:
            return None
        try:
            return json.loads(body)
        except ValueError:
            return {"_invalid": True}

    def send(self, msg):
        body = json.dumps({"jsonrpc": "2.0", **msg}).encode()
        self.out.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.out.flush()

    def reply(self, id, result=None):
        self.send({"id": id, "result": result})

    def error(self, id, code, message):
        self.send({"id": id, "error": {"code": code, "message": message}})

    def publish(self, uri):
        self.send({"method": "textDocument/publishDiagnostics",
                   "params": {"uri": uri, "diagnostics": diagnostics(self.docs[uri], path_of(uri), self.read)
                              if uri in self.docs else []}})

    def read(self, path):
        """The text of a file: that of the open document, which may not be saved yet, or else what is on the disk."""
        from .files import read_text
        for uri, text in self.docs.items():
            if path_of(uri) == path:
                return text
        return read_text(path)

    def publish_all(self, uri):
        """The diagnostics of a document that changed, and of the open ones that use its file."""
        self.publish(uri)
        path = path_of(uri)
        if path is None:
            return
        folder, name = os.path.split(path)
        for other in [u for u in self.docs if u != uri]:
            its = path_of(other)
            if its is not None and os.path.dirname(its) == folder and any(f == name for f, _ in Files(self.docs[other], its, self.read).everything()):
                self.publish(other)

    # --- handlers ----------------------------------------------------------
    def handle(self, msg):
        method, id, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if msg.get("_invalid"):
            return self.error(None, PARSE_ERROR, "invalid JSON")
        if method is None:                # a response to us; we send no requests
            return
        if method == "initialize":
            self.reply(id, {"capabilities": {"textDocumentSync": {"openClose": True, "change": 1},
                                             "completionProvider": {"triggerCharacters": ["."]},
                                             "definitionProvider": True, "hoverProvider": True,
                                             "documentFormattingProvider": True},
                            "serverInfo": {"name": "boreas"}})
        elif method == "shutdown":
            self.shutting_down = True
            self.reply(id)
        elif method == "textDocument/didOpen":
            doc = params["textDocument"]
            self.docs[doc["uri"]] = doc["text"]
            self.publish_all(doc["uri"])
        elif method == "textDocument/didChange":
            uri = params["textDocument"]["uri"]
            changes = params.get("contentChanges") or []
            if changes:                   # full-document sync: the last change is the whole text
                self.docs[uri] = changes[-1]["text"]
                self.publish_all(uri)
        elif method == "textDocument/didClose":
            uri = params["textDocument"]["uri"]
            self.docs.pop(uri, None)
            self.publish_all(uri)         # clears the squiggles
        elif method == "textDocument/completion":
            from .completion import completions
            pos = params["position"]
            src = self.docs.get(params["textDocument"]["uri"], "")
            self.reply(id, {"isIncomplete": False, "items": completions(src, pos["line"], pos["character"])})
        elif method in ("textDocument/definition", "textDocument/hover"):
            from .navigation import definition, hover
            try:
                pos = params["position"]
                uri = params["textDocument"]["uri"]
            except (KeyError, TypeError):
                return self.error(id, INVALID_PARAMS, "position and textDocument are required")
            src = self.docs.get(uri, "")
            where = pos["line"], pos["character"], path_of(uri), self.read
            self.reply(id, definition(src, uri, *where) if method == "textDocument/definition" else hover(src, *where))
        elif method == "textDocument/formatting":
            from .formatter import formatting_edits
            try:
                uri = params["textDocument"]["uri"]
            except (KeyError, TypeError):
                return self.error(id, INVALID_PARAMS, "textDocument is required")
            try:
                self.reply(id, formatting_edits(self.docs.get(uri, ""), params.get("options")))
            except LangError as e:        # a character Boreas can't read: leave the text alone
                self.error(id, REQUEST_FAILED, f"can't format: {e}")
        elif id is not None:              # a request we do not support
            self.error(id, METHOD_NOT_FOUND, f"method not supported: {method}")

    def run(self):
        """Serve until `exit` or end of input. Returns the process exit status."""
        while True:
            msg = self.read_message()
            if msg is None:
                return 1
            if msg.get("method") == "exit":
                return 0 if self.shutting_down else 1
            self.handle(msg)


def serve():
    sys.exit(Server(sys.stdin.buffer, sys.stdout.buffer).run())
