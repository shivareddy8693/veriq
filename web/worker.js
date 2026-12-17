importScripts("pyodide.js");
async function init() {
  const py = await loadPyodide({ indexURL: new URL("./", self.location).href });
  for (const name of [
    "core.py",
    "policy_rules.json",
    "vectors.json",
    "pdf.zip",
  ]) {
    const r = await fetch(name);
    if (!r.ok) throw Error("Unable to load " + name);
    const buf = await r.arrayBuffer();
    if (name.endsWith(".zip")) py.unpackArchive(buf, "zip");
    else py.FS.writeFile(name, new Uint8Array(buf));
  }
  py.runPython(`
import json, core
from pathlib import Path
vectors=json.loads(Path("vectors.json").read_text())["vectors"]
def search(codes):
    query=list(map(sum,zip(*(vectors[k] for k in codes or ["CLEAN"]))))
    def score(key):
        return sum(a*b for a,b in zip(query,vectors[key]))
    return sorted(core.POLICY,key=score,reverse=True)[:3]
def run():
    try:
        packet=core.parse([Path(n).read_bytes() for n in core.FILES])
        return json.dumps(dict(cases=core.analyze(packet,search)))
    except Exception as exc:
        return json.dumps(dict(error=str(exc)))
 `);
  return py;
}
self.onmessage = async ({ data }) => {
  try {
    const py = await init();
    for (const file of data)
      py.FS.writeFile(file.name, new Uint8Array(await file.arrayBuffer()));
    self.postMessage(JSON.parse(py.runPython("run()")));
  } catch (e) {
    self.postMessage({
      error:
        "Processing failed. Check the file templates and retry. " + e.message,
    });
  }
};
