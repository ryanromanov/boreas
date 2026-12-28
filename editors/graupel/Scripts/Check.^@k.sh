#!/bin/sh
# %%%{CotEditorXInput=AllText}%%%
# %%%{CotEditorXOutput=Discard}%%%
# Checks the current document without running it. Errors and warnings appear in the Console
# as file:line:col: message. Uses the editor text, so unsaved changes are included. Control-Command-K.
# Modules in other files are looked for in the document's folder, so an untitled document finds none.
out=$(~/.local/bin/boreas check - ${1:+--path "$1"} 2>&1)
status=$?
# Warnings alone leave the exit status 0, so show the output either way.
if [ -n "$out" ]; then
  echo "$out" >&2
fi
if [ $status -ne 0 ]; then
  exit 1
fi
echo "${1:-untitled}: no errors" >&2
