"""`boreas lsp`: the language server reports check errors as diagnostics."""
import io, json, os, subprocess, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boreas.lsp import Server, diagnostics

ROOT = os.path.join(os.path.dirname(__file__), "..")
GOOD = 'program t\n  println("hi")\nend program\n'
BAD = "program t\n  println(1 +)\nend program\n"
URI = "file:///tmp/x.bor"


def frame(msg):
    body = json.dumps({"jsonrpc": "2.0", **msg}).encode()
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def talk(*msgs, raw=b""):
    """Send messages to an in-process server; return (replies, exit status)."""
    out = io.BytesIO()
    status = Server(io.BytesIO(b"".join(map(frame, msgs)) + raw), out).run()
    data, replies = out.getvalue(), []
    while data:
        head, _, rest = data.partition(b"\r\n\r\n")
        n = int(head.split(b":")[1])
        replies.append(json.loads(rest[:n]))
        data = rest[n:]
    return replies, status


def open_doc(text, uri=URI):
    return {"method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": uri, "languageId": "boreas", "version": 1, "text": text}}}


def change(text, uri=URI):
    return {"method": "textDocument/didChange",
            "params": {"textDocument": {"uri": uri, "version": 2}, "contentChanges": [{"text": text}]}}


class DiagnosticsTests(unittest.TestCase):
    def test_clean_source_has_none(self):
        self.assertEqual(diagnostics(GOOD), [])

    def test_error_at_the_line_end_covers_its_last_character(self):
        (d,) = diagnostics(BAD)
        self.assertEqual(d["range"], {"start": {"line": 1, "character": 13}, "end": {"line": 1, "character": 14}})
        self.assertEqual((d["severity"], d["source"]), (1, "boreas"))
        self.assertIn("expected an expression", d["message"])

    def test_a_syntax_error_covers_what_it_is_about(self):
        for line, marked in (("  x = (2x)) + 1", "x"), ("  x = (x other) + 1", "other"), ("  x = x) + 1", ")"),
                             ("  x = 2(x + 1)", "(")):
            (d,) = diagnostics(f"program t\n  int :: x = 1\n{line}\nend program\n")
            start, end = d["range"]["start"], d["range"]["end"]
            self.assertEqual((start["line"], end["line"]), (2, 2), line)
            self.assertEqual(line[start["character"]:end["character"]], marked, line)

    def test_a_syntax_error_of_unknown_length_runs_to_line_end(self):
        (d,) = diagnostics("program t\n  int :: x = 1\n  x = x .eq. 1\nend program\n")
        self.assertEqual((d["range"]["start"]["character"], d["range"]["end"]["character"]), (8, 14))

    def test_an_unused_variable_is_a_warning(self):
        (d,) = diagnostics("program t\n  int :: total = 0\n  println(1)\nend program\n")
        self.assertEqual((d["severity"], d["message"]), (2, "'total' is never used"))
        self.assertEqual(d["range"], {"start": {"line": 1, "character": 9}, "end": {"line": 1, "character": 14}})

    def test_errors_and_warnings_come_together(self):
        found = diagnostics("program t\n  int :: total = 0\n  println(missing)\nend program\n")
        self.assertEqual([(d["severity"], d["range"]["start"]["line"]) for d in found], [(1, 2), (2, 1)])

    def test_error_without_a_column_covers_the_line(self):
        (d,) = diagnostics("struct r\n  int :: a\n  int :: a\nend struct\n" + GOOD)
        self.assertEqual(d["range"]["start"], {"line": 2, "character": 0})
        self.assertEqual(d["range"]["end"], {"line": 2, "character": len("  int :: a")})

    def test_crlf_does_not_leak_into_the_range(self):
        (d,) = diagnostics(BAD.replace("\n", "\r\n"))
        self.assertEqual(d["range"]["end"]["character"], 14)


class ServerTests(unittest.TestCase):
    def test_hover_without_a_position_is_an_invalid_params_error(self):
        replies, _ = talk({"id": 8, "method": "textDocument/hover", "params": {}})
        self.assertEqual(replies[0]["error"]["code"], -32602)

    def test_initialize_advertises_full_sync(self):
        (r,), status = talk({"id": 1, "method": "initialize", "params": {}})
        self.assertEqual(r["id"], 1)
        self.assertEqual(r["result"]["capabilities"]["textDocumentSync"], {"openClose": True, "change": 1})

    def test_open_then_fix_then_close(self):
        replies, _ = talk(open_doc(BAD), change(GOOD), {"method": "textDocument/didClose",
                                                        "params": {"textDocument": {"uri": URI}}})
        counts = [len(r["params"]["diagnostics"]) for r in replies]
        self.assertEqual(counts, [1, 0, 0])
        self.assertTrue(all(r["method"] == "textDocument/publishDiagnostics" and r["params"]["uri"] == URI
                            for r in replies))

    def test_documents_are_independent(self):
        replies, _ = talk(open_doc(BAD, "file:///a.bor"), open_doc(GOOD, "file:///b.bor"))
        self.assertEqual([(r["params"]["uri"], len(r["params"]["diagnostics"])) for r in replies],
                         [("file:///a.bor", 1), ("file:///b.bor", 0)])

    def test_unknown_request_gets_an_error_but_unknown_notification_is_ignored(self):
        replies, _ = talk({"id": 7, "method": "textDocument/references", "params": {}}, {"method": "$/whatever"})
        self.assertEqual(len(replies), 1)
        self.assertEqual((replies[0]["id"], replies[0]["error"]["code"]), (7, -32601))

    def test_exit_status_depends_on_shutdown(self):
        self.assertEqual(talk({"id": 1, "method": "shutdown"}, {"method": "exit"})[1], 0)
        self.assertEqual(talk({"method": "exit"})[1], 1)
        self.assertEqual(talk()[1], 1)               # input ended without exit

    def test_bad_json_is_reported_and_the_server_keeps_going(self):
        replies, _ = talk(raw=b"Content-Length: 3\r\n\r\n{{{" + frame({"id": 2, "method": "initialize"}))
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1]["id"], 2)

    def test_non_ascii_text_survives_framing(self):
        replies, _ = talk(open_doc('program t\n  println("é→")\nend program\n'))
        self.assertEqual(replies[0]["params"]["diagnostics"], [])


class ProcessTests(unittest.TestCase):
    def test_boreas_lsp_command_over_real_pipes(self):
        data = b"".join(map(frame, [{"id": 1, "method": "initialize", "params": {}}, open_doc(BAD),
                                     {"id": 2, "method": "shutdown"}, {"method": "exit"}]))
        p = subprocess.run([sys.executable, "-m", "boreas", "lsp"], input=data, capture_output=True,
                           cwd=ROOT, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.count(b"Content-Length"), 3)
        self.assertIn(b"publishDiagnostics", p.stdout)


if __name__ == "__main__":
    unittest.main()
