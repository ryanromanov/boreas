#!/bin/sh
# %%%{CotEditorXInput=AllText}%%%
# %%%{CotEditorXOutput=Discard}%%%
# Checks the current document without running it. Errors and warnings appear in the Console
# as file:line:col: message. Uses the editor text, so unsaved changes are included. Control-Command-K.
# Modules in other files are looked for in the document's folder, so an untitled document finds none.
out=$(~/.local/bin/boreas check - ${1:+--path "$1"} 2>&1)
status=$?
if [ -n "$out" ]; then
  echo "$out" >&2
fi
# Always exit 0: Graupel 1.0.4 and earlier hide what a script printed when it exits with another status.
if [ $status -eq 0 ]; then
  echo "${1:-untitled}: no errors" >&2
fi
exit 0
