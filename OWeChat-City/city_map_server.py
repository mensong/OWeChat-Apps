"""HTTP service for the Q-version city map.

Endpoints
---------
GET /district?building=<楼栋名>&desc=<描述>  -> PNG; target label becomes "楼栋名\n描述"
GET /district?district=<分区名>   -> PNG of the named district
GET /district?district_id=D01     -> PNG of the district with that id
GET /district                     -> full city map PNG (no name given)
GET /map                          -> full city map PNG
GET /list                         -> district / building index (JSON)
GET /health                       -> status (JSON)

Start:  python city_map_server.py   (optional env PORT, default 8765)
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image

from city_render import draw_buildings

BASE = Path(__file__).resolve().parent
TILE = 24

GROUND = Image.open(BASE / "city_ground.png").convert("RGB")
FULL_MAP_PATH = BASE / "city_map_50x50.png"

with open(BASE / "city_buildings.json", encoding="utf-8") as f:
    BUILDINGS = json.load(f)
with open(BASE / "city_districts.json", encoding="utf-8") as f:
    DISTRICTS = json.load(f)

BUILDING_BY_NAME = {b["name"]: b for b in BUILDINGS}
DISTRICT_BY_ID = {d["id"]: d for d in DISTRICTS}
DISTRICT_BY_NAME = {d["name"]: d for d in DISTRICTS}
BUILDINGS_BY_DISTRICT = {}
for b in BUILDINGS:
    BUILDINGS_BY_DISTRICT.setdefault(b["district_id"], []).append(b)


def render_district(district, label_overrides=None):
    # crop bounds include the roads bordering the district
    x0 = district.get("crop_x0", district["x0"])
    y0 = district.get("crop_y0", district["y0"])
    x1 = district.get("crop_x1", district["x1"])
    y1 = district.get("crop_y1", district["y1"])
    crop = GROUND.crop((x0 * TILE, y0 * TILE, x1 * TILE, y1 * TILE))

    subset = BUILDINGS_BY_DISTRICT.get(district["id"], [])
    if label_overrides:
        subset = [
            dict(b, label=label_overrides[b["name"]]) if b["name"] in label_overrides else b
            for b in subset
        ]
    draw_buildings(
        crop,
        subset,
        origin_x=x0, origin_y=y0, tile=TILE,
    )
    buf = BytesIO()
    crop.save(buf, "PNG")
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("[http] %s - %s" % (self.address_string(), fmt % args))

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, status=200):
        self._send(status, "application/json; charset=utf-8",
                   json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _send_png(self, data):
        self._send(200, "image/png", data)

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        if parsed.path == "/health":
            self._send_json({
                "status": "ok",
                "districts": len(DISTRICTS),
                "buildings": len(BUILDINGS),
            })
            return

        if parsed.path == "/list":
            self._send_json({
                "districts": [
                    {"id": d["id"], "name": d["name"], "type": d["type"],
                     "bounds": [d["x0"], d["y0"], d["x1"], d["y1"]],
                     "crop_bounds": [d.get("crop_x0", d["x0"]), d.get("crop_y0", d["y0"]),
                                     d.get("crop_x1", d["x1"]), d.get("crop_y1", d["y1"])],
                     "buildings": d["buildings"]}
                    for d in DISTRICTS
                ],
                "buildings": [
                    {"name": b["name"], "district_id": b["district_id"],
                     "district_name": b["district_name"]}
                    for b in BUILDINGS
                ],
            })
            return

        if parsed.path == "/map":
            self._send_png(FULL_MAP_PATH.read_bytes())
            return

        if parsed.path == "/district":
            building_name = query.get("building", [None])[0]
            district_name = query.get("district", [None])[0]
            district_id = query.get("district_id", [None])[0]

            desc = query.get("desc", [None])[0]
            target_building = None

            if building_name:
                building = BUILDING_BY_NAME.get(building_name)
                if not building:
                    self._send_json({"error": "楼栋不存在: %s" % building_name}, 404)
                    return
                target_building = building
                district = DISTRICT_BY_ID[building["district_id"]]
            elif district_name:
                district = DISTRICT_BY_NAME.get(district_name)
                if not district:
                    # be forgiving: a building name may be passed to `district`
                    building = BUILDING_BY_NAME.get(district_name)
                    if building:
                        target_building = building
                        district = DISTRICT_BY_ID[building["district_id"]]
                if not district:
                    self._send_json(
                        {"error": "分区/楼栋不存在: %s（district 参数请传分区名，楼栋请用 building 参数）" % district_name},
                        404,
                    )
                    return
            elif district_id:
                district = DISTRICT_BY_ID.get(district_id)
                if not district:
                    self._send_json({"error": "分区编号不存在: %s" % district_id}, 404)
                    return
            else:
                # no name given -> return the whole city
                self._send_png(FULL_MAP_PATH.read_bytes())
                return

            label_overrides = {}
            if target_building and desc:
                # accept both real newlines (%0A) and literal "\\n" in the query
                desc_text = desc.replace("\\n", "\n")
                if desc_text.strip():
                    label_overrides[target_building["name"]] = (
                        target_building["name"] + "\n" + desc_text
                    )

            self._send_png(render_district(district, label_overrides))
            return

        self._send_json({"error": "未知接口: %s" % parsed.path}, 404)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("City map service listening on http://127.0.0.1:%d" % port)
    print("Try: http://127.0.0.1:%d/district?building=%s" % (port, BUILDINGS[0]["name"]))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
        server.server_close()
