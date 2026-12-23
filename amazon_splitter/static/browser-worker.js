"use strict";

let browserEngine;

async function initialize() {
  importScripts("/static/pyodide/pyodide.js");
  const py = await loadPyodide({indexURL: "/static/pyodide/"});
  const archive = await fetch("/static/browser-engine.zip");
  if (!archive.ok) throw new Error("The browser workspace could not load.");
  py.FS.writeFile("/browser-engine.zip", new Uint8Array(await archive.arrayBuffer()));
  py.runPython(`
import json
import sys

sys.path.insert(0, '/browser-engine.zip')
from amazon_splitter.browser_workspace import dispatch

def dispatch_json(text):
    try:
        return json.dumps({'value': dispatch(*json.loads(text))}, allow_nan=False)
    except ValueError as error:
        return json.dumps({'error': str(error)})
`);
  return py.globals.get("dispatch_json");
}

self.onmessage = async ({data: {id, args}}) => {
  try {
    browserEngine ||= initialize();
    const run = await browserEngine;
    self.postMessage({id, ...JSON.parse(run(JSON.stringify(args)))});
  } catch {
    self.postMessage({id, error: "The browser workspace could not process this request. Reload the page and try again."});
  }
};
