import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def js(expr: str, module="galaxy/math.js"):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = (f"import * as G from {json.dumps((FRONTEND / module).as_uri())};"
              f"console.log(JSON.stringify({expr}));")
    r = subprocess.run([node, "--input-type=module", "-e", script],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


PLANETS = json.dumps([
    {"id": "family", "label": "Family", "count": 3, "members": [
        {"id": "person:1", "label": "Ammi", "sub": "mother", "weight": 4},
        {"id": "person:2", "label": "Abbu", "sub": "father", "weight": 1},
        {"id": "person:3", "label": "Sara Khan", "sub": "sister", "weight": 0}]},
    {"id": "places", "label": "Places", "count": 1, "members": [
        {"id": "place:1", "label": "Lahore", "sub": "city", "weight": 2}]},
    {"id": "work", "label": "Work", "count": 0, "members": []},
])


def test_planet_layout_is_deterministic_and_separated():
    a = js(f"G.layoutPlanets({PLANETS})")
    b = js(f"G.layoutPlanets({PLANETS})")
    assert a == b
    import math
    for i, p in enumerate(a):
        for q in a[i + 1:]:
            d = math.dist(p["center"], q["center"])
            assert d > p["radius"] * 3 + q["radius"] * 3, (p, q)
    assert a[0]["radius"] > a[2]["radius"]      # more members, bigger planet


def test_many_planets_stay_apart():
    many = json.dumps([{"id": f"p{i}", "count": 400} for i in range(36)])
    lay = js(f"G.layoutPlanets({many})")
    import math
    closest = min(math.dist(p["center"], q["center"])
                  for i, p in enumerate(lay) for q in lay[i + 1:])
    assert closest > 2 * 3.4 + 1


def test_member_orbits_clear_the_planet_and_move():
    r = js("(() => { const P = " + PLANETS + "; const o = G.layoutMembers(P[0], 2);"
           " return { o, p0: G.memberPosition(o[0], [10,0,0], 0), p1: G.memberPosition(o[0], [10,0,0], 5) }; })()")
    import math
    assert all(o["orbit"] > 2 * 1.5 for o in r["o"])
    d0 = math.dist(r["p0"], [10, 0, 0])
    assert abs(d0 - r["o"][0]["orbit"]) < 1e-6          # stays on its orbit
    assert r["p0"] != r["p1"]
    assert r["o"][0]["size"] > r["o"][2]["size"]        # weight → size


def test_member_shells_grow():
    many = json.dumps({"id": "x", "members": [{"id": f"m{i}", "weight": 0} for i in range(60)]})
    o = js(f"G.layoutMembers({many}, 2)")
    assert len(o) == 60
    assert max(x["orbit"] for x in o) > min(x["orbit"] for x in o) + 1


def test_projection_centre_and_behind():
    r = js("(() => { const v = G.lookAt([0,0,10],[0,0,0]); const p = G.perspective(1, 2, 0.1, 100);"
           " const vp = G.mul(p, v); return [G.project(vp, [0,0,0], 200, 100), G.project(vp, [0,0,20], 200, 100)]; })()")
    c, behind = r
    assert c["front"] and abs(c["x"] - 100) < 1e-6 and abs(c["y"] - 50) < 1e-6
    assert abs(c["depth"] - 10) < 1e-6
    assert behind["front"] is False


def test_projection_up_is_up_on_screen():
    r = js("(() => { const vp = G.mul(G.perspective(1, 1, 0.1, 100), G.lookAt([0,0,10],[0,0,0]));"
           " return [G.project(vp, [0,1,0], 100, 100), G.project(vp, [1,0,0], 100, 100)]; })()")
    up, right = r
    assert up["y"] < 50 and right["x"] > 50


def test_pick_prefers_member_in_front_and_nearest_planet():
    r = js("""[
      G.pick({x:50,y:50}, [{id:'a',x:50,y:50,r:30,depth:20,front:true}], [{id:'m',planet:'a',x:53,y:50,depth:15,front:true}]),
      G.pick({x:50,y:50}, [{id:'a',x:50,y:50,r:30,depth:20,front:true}], [{id:'m',planet:'b',x:53,y:50,depth:40,front:true}]),
      G.pick({x:50,y:50}, [{id:'a',x:50,y:50,r:30,depth:20,front:true},{id:'b',x:55,y:50,r:30,depth:10,front:true}], []),
      G.pick({x:500,y:50}, [{id:'a',x:50,y:50,r:30,depth:20,front:true}], []),
      G.pick({x:50,y:50}, [{id:'a',x:50,y:50,r:30,depth:20,front:false}], []),
    ]""")
    assert r[0] == {"kind": "member", "id": "m", "planet": "a", "depth": 15}
    assert r[1]["kind"] == "planet" and r[1]["id"] == "a"
    assert r[2]["id"] == "b"
    assert r[3] is None and r[4] is None


def test_search_ranks_prefix_first_and_folds_accents():
    r = js(f"G.search({PLANETS}, 'a')")
    labels = [h["label"] for h in r]
    assert labels[:2] == ["Abbu", "Ammi"]
    assert js(f"G.search({PLANETS}, 'khan')")[0]["label"] == "Sara Khan"
    assert js(f"G.search({PLANETS}, 'CITY')")[0]["id"] == "place:1"
    assert js(f"G.search({PLANETS}, 'plac')")[0] == {
        "kind": "planet", "id": "places", "label": "Places", "planet": "places", "score": 0}
    assert js(f"G.search({PLANETS}, '  ')") == []
    acc = json.dumps([{"id": "p", "label": "P", "members": [{"id": "x", "label": "Zoë"}]}])
    assert js(f"G.search({acc}, 'zoe')")[0]["id"] == "x"


def test_theme_uniforms():
    t = json.dumps({"surface": "desert", "palette": {"primary": "#ff0000", "secondary": "#00ff00",
                    "accent": "#0000ff"}, "atmosphere": {"color": "#ffffff", "density": 3},
                    "rings": {"enabled": True, "color": "#808080", "tilt": 90, "width": 0.5},
                    "glow": 0.5})
    u = js(f"G.themeUniforms({t}, 'family')")
    assert u["preset"] == 3
    assert u["primary"] == [1, 0, 0] and u["secondary"] == [0, 1, 0] and u["accent"] == [0, 0, 1]
    assert u["density"] == 1 and u["rings"] is True
    assert abs(u["ringTilt"] - 1.0471975) < 1e-5            # clamped to 60°
    assert js("G.themeUniforms({surface:'plasma'}, 'x').preset") == 0
    assert js("G.hexToRgb('nope')") == [1, 1, 1]


def test_fly_and_frame():
    r = js("(() => { const a = {target:[0,0,0], dist:100, yaw:3.0, pitch:0.5};"
           " const b = {target:[10,0,0], dist:10, yaw:-3.0, pitch:0.3};"
           " return [G.flyStep(a,b,0), G.flyStep(a,b,1), G.flyStep(a,b,0.5)]; })()")
    s0, s1, mid = r
    assert s0["dist"] == 100 and s1["dist"] == 10 and s1["target"] == [10, 0, 0]
    import math
    assert abs(s1["yaw"] - (-3.0 + 2 * math.pi)) < 1e-9 or abs(s1["yaw"] + 3.0) < 1e-9
    assert abs(mid["yaw"]) > 3.0                                # short way round, through ±π
    f = js("G.framePlanet([10,0,0], 2, 6, {pitch: 0})")
    assert f["target"] == [10, 0, 0] and f["dist"] >= 15 and f["pitch"] >= 0.18


def test_this_planet_and_fps_policy_and_governor():
    assert js("G.resolveThisPlanet('make this planet warmer', 'Family')") == "make the Family planet warmer"
    assert js("G.resolveThisPlanet('make it blue', 'Places')") == "make the Places planet blue"
    assert js("G.resolveThisPlanet('make the work planet blue', 'Places')") == "make the work planet blue"
    assert js("G.targetFps({dragging:true, sinceInputMs:0})") == 60
    assert js("G.targetFps({sinceInputMs:500})") == 30
    assert js("G.targetFps({sinceInputMs:99999})") == 8
    assert js("G.targetFps({sinceInputMs:99999, reduced:true})") == 0
    assert js("G.targetFps({sinceInputMs:99999, reduced:true, dirty:true})") == 30
    q = js("(() => { const s = {quality:1, slow:0, fast:0}; for (let i=0;i<8;i++) G.governor(s, 100, 30); return s.quality; })()")
    assert q == 0.875
