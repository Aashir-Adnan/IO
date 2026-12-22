import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
node = shutil.which("node")
pytestmark = pytest.mark.skipif(node is None, reason="node not installed")


def _run(js):
    r = subprocess.run([node, "--input-type=module", "-e", js],
                       capture_output=True, text=True, cwd=FRONTEND)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_library_view_and_api_exports():
    """The merged library view (folders + photo grid + inspector) and the
    file / gallery API surface it needs."""
    js = f"""
    import * as lib from {json.dumps((FRONTEND / 'views/library.js').as_uri())};
    if (typeof lib.mount !== 'function') throw new Error('no library.mount');
    if (typeof lib.mountFolders !== 'function') throw new Error('no library.mountFolders');

    import * as card from {json.dumps((FRONTEND / 'components/card.js').as_uri())};
    if (typeof card.renderCard !== 'function') throw new Error('no renderCard');

    import * as api from {json.dumps((FRONTEND / 'api.js').as_uri())};
    const c = api.Api('');
    const need = ['files','registerFile','forgetFile','reindexFiles','filesStatus',
                  'fileContent','openFolder','caption','captionConfirm','transcribeAudio'];
    for (const m of need)
      if (typeof c[m] !== 'function') throw new Error('missing api.' + m);
    console.log('ok');
    """
    assert _run(js) == "ok"


def test_history_component_exports():
    js = f"""
    import * as h from {json.dumps((FRONTEND / 'components/history.js').as_uri())};
    if (typeof h.HistoryList !== 'function') throw new Error('no HistoryList');
    console.log('ok');
    """
    assert _run(js) == "ok"


def test_tasklist_card_has_interactive_checkbox():
    src = (FRONTEND / "components" / "card.js").read_text()
    assert "task-check" in src and "editRecord" in src


def test_collection_card_renders_with_add_field():
    src = (FRONTEND / "components" / "card.js").read_text()
    assert 'card.type === "collection"' in src or "collection" in src
    assert "card-collection" in src


def test_records_row_has_status_toggle():
    src = (FRONTEND / "views" / "records.js").read_text()
    assert "record-check" in src


def test_records_view_has_collection_filter_chips():
    src = (FRONTEND / "views" / "records.js").read_text()
    assert "ctx.api.collections()" in src
    assert "col-filter" in src

    js = f"""
    import * as api from {json.dumps((FRONTEND / 'api.js').as_uri())};
    const c = api.Api('');
    if (typeof c.collections !== 'function') throw new Error('missing api.collections');
    console.log('ok');
    """
    assert _run(js) == "ok"


def test_completion_gate_renders_numbered_choice_buttons():
    """The which-one completion gate parses numbered lines out of frame.text
    and renders one button per candidate (class 'gate-choice')."""
    src = (FRONTEND / "views" / "conversation.js").read_text()
    assert "gate-choice" in src
    assert r"/^\s*(\d+)\.\s+(.+?)\s*$/gm" in src
    assert "frame.pending_token }" in src


def test_confirm_done_gate_no_button_reaches_the_server():
    """A "Did you finish X?" gate (gate_kind confirm_done): its No button must
    send "no" with the token — the server then files the original note.
    Dismissing locally would leave it unfiled."""
    src = (FRONTEND / "views" / "conversation.js").read_text()
    assert 'frame.gate_kind === "confirm_done"' in src
    assert 'sendTurn(ctx, "no", { confirmToken: frame.pending_token })' in src


def test_mic_and_stt_wiring():
    js = f"""
    import * as mic from {json.dumps((FRONTEND / 'mic.js').as_uri())};
    if (typeof mic.createMic !== 'function') throw new Error('no createMic');
    import * as sx from {json.dumps((FRONTEND / 'vendor/soniox.js').as_uri())};
    if (typeof sx.SonioxStream !== 'function') throw new Error('no SonioxStream');
    import * as api from {json.dumps((FRONTEND / 'api.js').as_uri())};
    const c = api.Api('');
    for (const m of ['sttMode','sttStreamToken','transcribeAudio'])
      if (typeof c[m] !== 'function') throw new Error('missing api.' + m);
    console.log('ok');
    """
    assert _run(js) == "ok"


def test_files_card_shows_unique_file_names():
    js = f"""
    import {{ uniqueHits, fileName }} from {json.dumps((FRONTEND / 'components/card.js').as_uri())};
    const hits = uniqueHits([{{path: '/a/Home/boiler.md'}}, {{path: '/a/Home/boiler.md'}}, {{path: 'C:\\\\x\\\\q3.md'}}]);
    console.log(JSON.stringify(hits.map(h => fileName(h.path))));
    """
    assert json.loads(_run(js)) == ["boiler.md", "q3.md"]


def _lib(body):
    js = (f"import * as L from {json.dumps((FRONTEND / 'views/library.js').as_uri())};\n"
          f"console.log(JSON.stringify((() => {{ {body} }})()));")
    return json.loads(_run(js))


ITEMS = [{"path": p} for p in [
    "/r/readme.md", "/r/Home/boiler.md", "/r/Home/garden.png",
    "/r/Travel/packing.md", "/r/Travel/Japan/fuji.png", "/r/Travel/Japan/itinerary.md",
    "/r/Work/q3-plan.md",
]]


def test_folder_view_shows_subfolders_not_a_flat_list():
    out = _lib(f"const v = L.folderView({json.dumps(ITEMS)}, '/r');"
               "return { folders: v.folders.map(f => [f.name, f.count]), files: v.files.map(f => f.path) };")
    assert out == {"folders": [["Home", 2], ["Travel", 3], ["Work", 1]], "files": ["/r/readme.md"]}
    out = _lib(f"const v = L.folderView({json.dumps(ITEMS)}, '/r', '/r/Travel');"
               "return { folders: v.folders.map(f => f.path), files: v.files.map(f => f.path) };")
    assert out == {"folders": ["/r/Travel/Japan"], "files": ["/r/Travel/packing.md"]}


def test_folder_view_handles_windows_paths():
    items = [{"path": r"C:\d\Work\a.md"}, {"path": r"C:\d\b.md"}]
    out = _lib(f"const v = L.folderView({json.dumps(items)}, {json.dumps(r'C:\d')});"
               "return [v.folders.map(f => f.name), v.files.length];")
    assert out == [["Work"], 1]


def test_folder_tree_expands_along_the_browsed_path():
    out = _lib(f"return L.folderTree({json.dumps(ITEMS)}, '/r', '/r/Travel/Japan')"
               ".map(f => [f.name, f.depth, f.expanded, f.current]);")
    assert out == [["Home", 0, False, False], ["Travel", 0, True, False],
                   ["Japan", 1, True, True], ["Work", 0, False, False]]


def test_crumbs():
    assert _lib("return L.crumbs('/r', '/r/Travel/Japan').map(c => c.name);") == ["r", "Travel", "Japan"]
    assert _lib("return L.crumbs('/r').map(c => c.path);") == ["/r"]


def test_doc_glyph_and_ask_noun():
    out = _lib("return [L.docGlyph('/a/x.md','doc'), L.docGlyph('/a/x.MARKDOWN','doc'),"
               " L.docGlyph('/a/x.pdf','doc'), L.docGlyph('/a/x.txt','doc'), L.docGlyph('/a/x.bin','file'),"
               " L.askNoun('image'), L.askNoun('doc'), L.askNoun('video')];")
    assert out == ["fileMd", "fileMd", "filePdf", "fileText", "file", "photo", None, "video"]


def test_people_view_and_api_surface():
    js = f"""
    import * as p from {json.dumps((FRONTEND / 'views/people.js').as_uri())};
    if (typeof p.mountPeople !== 'function') throw new Error('no mountPeople');
    const line = p.progressLine;
    const base = {{ enabled: true, photos: 10, analysed: 4, current: 'a.jpg', paused: false,
                   models: {{ download: {{ done: 5, total: 10, error: null }} }} }};
    if (line({{ enabled: false }}) !== '') throw new Error('off shows nothing');
    if (!line({{ ...base, state: 'downloading' }}).includes('50%')) throw new Error('download pct');
    if (!line({{ ...base, state: 'running' }}).includes('4 of 10')) throw new Error('running');
    if (!line({{ ...base, state: 'waiting' }}).startsWith('Waiting while you chat')) throw new Error('waiting');
    if (!line({{ ...base, state: 'paused' }}).startsWith('Paused')) throw new Error('paused');
    if (!line({{ ...base, state: 'idle', analysed: 10 }}).startsWith('Up to date')) throw new Error('idle');

    import * as api from {json.dumps((FRONTEND / 'api.js').as_uri())};
    const c = api.Api('');
    for (const m of ['facesStatus','facesEnable','facesPause','facesFolderAdd','facesFolderRemove',
                     'facesPeople','facesCluster','facesName','facesMerge','facesHide',
                     'facesReject','facesDeleteAll'])
      if (typeof c[m] !== 'function') throw new Error('missing api.' + m);
    console.log('ok');
    """
    assert _run(js) == "ok"
