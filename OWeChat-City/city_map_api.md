# 城市地图 HTTP 接口文档

Q 版 2D 城市地图的只读图片服务。服务从地面 PNG 中裁剪指定分区，再把该分区的楼栋与名称标签叠加回去，返回 PNG；也可返回整张城市地图。

## 1. 启动服务

依赖：Python 3 + Pillow（代码仅用标准库 `http.server` 起服务）。

```bash
python city_map_server.py            # 默认 127.0.0.1:8765
PORT=33393 python city_map_server.py # 自定义端口
```

启动后可访问 `http://127.0.0.1:<端口>/health` 确认状态。

服务读取同目录下的静态文件：

| 文件 | 说明 |
| --- | --- |
| `city_ground.png` | 地面底图：草地、路网、河流、树木、喷泉、网格线、边框；**不含楼栋** |
| `city_buildings.json` | 楼栋数据：名称、类型、格子坐标、所属分区、颜色 |
| `city_districts.json` | 分区数据：名称、类型、边界、含道路的裁剪边界、楼栋名单 |
| `city_map_50x50.png` | 完整城市地图（由 `generate_city_map.py` 生成，供 `/map` 直接返回） |

数据/底图由 `generate_city_map.py` 生成，图片渲染逻辑在 `city_render.py`；修改生成参数后需重新运行生成脚本并重启服务。

## 2. 接口总览

所有接口均为 **GET**，只绑定在本机 `127.0.0.1`。

| 接口 | 参数 | 返回 |
| --- | --- | --- |
| `/district` | 无 | 完整城市地图 PNG |
| `/district` | `building=<楼栋名>` | 该楼所在分区的 PNG（含周边马路） |
| `/district` | `building=<楼栋名>&desc=<描述>` | 同上，但目标楼栋标签改为「楼栋名\n描述」 |
| `/district` | `district=<分区名>` | 指定分区的 PNG；找不到分区时会尝试按楼栋名匹配 |
| `/district` | `district_id=<分区编号>` | 指定编号分区的 PNG，如 `D01` |
| `/map` | 无 | 完整城市地图 PNG |
| `/list` | 无 | 分区与楼栋索引 JSON |
| `/health` | 无 | 服务状态 JSON |

### 参数优先级

`/district` 同时收到多个参数时，优先级为：

```
building  >  district  >  district_id
```

三者都不传时返回完整城市地图。

## 3. 接口详情

### 3.1 `GET /district`

按楼栋名、分区名或分区编号返回分区图。分区图会从地面底图裁剪出该分区：**裁剪范围向外扩展，包含紧贴街区的上下左右马路**（地图边缘处不越界），再叠加该分区内的楼栋与 13px 名称标签。

**请求参数**

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `building` | string | 否 | 楼栋名，如 `帝国大厦` |
| `desc` | string | 否 | 仅配合 `building` 使用。非空时目标楼栋的文字改为 `楼栋名\ndesc`；支持换行（URL 编码 `%0A`，或字面量 `\n`） |
| `district` | string | 否 | 分区名，可从 `/list` 获取；也兼容传楼栋名 |
| `district_id` | string | 否 | 分区编号，如 `D01` |

`desc` 只影响目标楼栋的标签，不影响其它楼栋；描述为空或仅空白时按原名称显示。标签会变成多行居中显示，字体仍为 13px。

**成功响应**

```
HTTP/1.1 200 OK
Content-Type: image/png
Cache-Control: no-store

<PNG 二进制>
```

**失败响应**

```
HTTP/1.1 404 Not Found
Content-Type: application/json; charset=utf-8

{"error": "楼栋不存在: XXX"}
```

**示例**

```bash
# 传楼栋名（推荐）
curl "http://127.0.0.1:8765/district?building=%E5%B8%9D%E5%9B%BD%E5%A4%A7%E5%8E%A6" -o district.png

# 带描述，标签变为「帝国大厦 / 地标建筑 / 办公大楼」（%0A 为换行）
curl "http://127.0.0.1:8765/district?building=%E5%B8%9D%E5%9B%BD%E5%A4%A7%E5%8E%A6&desc=%E5%9C%B0%E6%A0%87%E5%BB%BA%E7%AD%91%0A%E5%8A%9E%E5%85%AC%E5%A4%A7%E6%A5%BC" -o district_desc.png

# 传分区编号
curl "http://127.0.0.1:8765/district?district_id=D01" -o district.png

# 不传参数 -> 整张城市地图
curl "http://127.0.0.1:8765/district" -o city.png
```

中文参数需 URL 编码。Python 示例：

```python
import urllib.parse
import urllib.request

name = "帝国大厦"
url = "http://127.0.0.1:8765/district?building=" + urllib.parse.quote(name)
with urllib.request.urlopen(url) as resp:
    png = resp.read()
open("district.png", "wb").write(png)

# 带描述（desc 支持换行）
params = {"building": name, "desc": "地标建筑\n办公大楼"}
url = "http://127.0.0.1:8765/district?" + urllib.parse.urlencode(params)
with urllib.request.urlopen(url) as resp:
    png = resp.read()
open("district_desc.png", "wb").write(png)
```

### 3.2 `GET /map`

返回完整城市地图 PNG，等价于不带参数的 `/district`。

```
HTTP/1.1 200 OK
Content-Type: image/png
```

### 3.3 `GET /list`

返回分区和楼栋索引，用于查找分区名、分区编号和楼栋名。

**响应示例（结构）**

```json
{
  "districts": [
    {
      "id": "D01",
      "name": "示例花园",
      "type": "residential",
      "bounds": [0, 0, 6, 7],
      "crop_bounds": [0, 0, 8, 9],
      "buildings": ["示例楼"]
    }
  ],
  "buildings": [
    {
      "name": "示例楼",
      "district_id": "D01",
      "district_name": "示例花园"
    }
  ]
}
```

字段说明：

- `bounds`：分区街区本体的格子边界 `[x0, y0, x1, y1]`（不含道路）。
- `crop_bounds`：实际裁剪边界，已向外扩展包含周边马路。
- `type`：`park` / `plaza` / `commercial` / `residential`。

### 3.4 `GET /health`

```json
{"status": "ok", "districts": 25, "buildings": 48}
```

数量随重新生成数据而变化。

## 4. 数据文件结构

### `city_buildings.json`（数组）

```json
{
  "id": "B001",
  "name": "帝国大厦",
  "type": "commercial",
  "x": 14, "y": 16, "w": 3, "h": 3,
  "district_id": "D13",
  "district_name": "示例商务区",
  "body_color": "#F4B8C5",
  "roof_color": "#C77E91"
}
```

`x / y / w / h` 的单位是格子，地图共 50×50 格，每格 24 像素。

### `city_districts.json`（数组）

```json
{
  "id": "D01",
  "name": "示例花园",
  "type": "residential",
  "x0": 0, "y0": 0, "x1": 6, "y1": 7,
  "crop_x0": 0, "crop_y0": 0, "crop_x1": 8, "crop_y1": 9,
  "buildings": ["楼栋A", "楼栋B"]
}
```

## 5. 行为约定与注意事项

- 楼栋名称全局唯一；楼栋之间保留 1 格空隙，避免 13px 名称标签互相重叠。
- 名称标签统一使用 13px 微软雅黑；长名称可能略超出楼体，但会被夹取在图片范围内。
- 传入 `desc` 时，仅目标楼栋的标签变为多行（楼栋名 + 描述），仍居中显示；描述中的 `\n`（字面量）也会按换行处理。
- `/district` 的裁剪图包含街区周边马路，且只叠加该分区内的楼栋。
- 所有响应都带 `Cache-Control: no-store`，便于开发调试时立即看到新数据。
- 当前实现只监听 `127.0.0.1`，不对外网开放；如需局域网访问，需修改 `city_map_server.py` 中的绑定地址。
- 服务启动时一次性加载底图和 JSON；重新生成数据后必须重启服务。
