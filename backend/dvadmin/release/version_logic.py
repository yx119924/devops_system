# -*- coding: utf-8 -*-
"""版本记录的纯逻辑 —— **不 import Django**，可在离线环境直接单测。

为什么单独抽出来
----------------
本项目离线开发机没有 Django（`import django` 直接失败），`models.py` /
`views.py` 只能到目标机才验证得了。而真正容易写错的部分 ——
「版本号怎么排序」「明细去重」「manifest 怎么组装」—— 其实与 ORM 无关。
把它们抽成纯函数，就能在本地跑红→绿，而不是等上了目标机才发现顺序是乱的。

★ 版本号是**人工填**的，不能假设它一定规范
  `parse_version_no` 对任何输入都必须返回一个值（解析不出就给空元组），
  调用方不得因为"版本号长得奇怪"而抛异常 —— 否则一条脏数据能让整个列表 500。
"""
import re

# 连续数字组：`v2.3.0.0` → ['2','3','0','0']
_NUM_RE = re.compile(r'\d+')

SERVICE_NAME_MAX = 64
IMAGE_MAX = 255
VERSION_NO_MAX = 64
SQL_VERSION_MAX = 64
CONFIG_VERSION_MAX = 64


def parse_version_no(value):
    """把版本号解析成可比较的整数元组。

    >>> parse_version_no('v2.3.0.0')
    (2, 3, 0, 0)
    >>> parse_version_no('2.10.0') > parse_version_no('2.9.9')
    True
    >>> parse_version_no('')
    ()
    >>> parse_version_no(None)
    ()

    ★ 只取前 6 组数字：`v2.3.0.0_2026120300` 这种「版本_时间戳」的写法，
      第 5 组是构建批次，参与排序是对的；但再往后就没有意义了，
      截断可以避免超长字符串拖慢排序。
    """
    if not value:
        return ()
    return tuple(int(x) for x in _NUM_RE.findall(str(value))[:6])


def normalize_version_no(value):
    """版本号归一：去首尾空白、去内部空格。空值返回空串（由调用方判必填）。"""
    if value is None:
        return ''
    return str(value).replace(' ', '').strip()[:VERSION_NO_MAX]


def clean_text(value, max_len):
    """通用清洗：None → ''，去首尾空白，硬截断。

    ★ 截断而不是报错：超长只可能来自粘贴，直接拒绝会让用户反复试；
      截断后能在页面上看见"少了"，反而更容易发现。
    """
    if value is None:
        return ''
    return str(value).strip()[:max_len]


def image_tag(image):
    """从完整镜像地址里取出 tag；取不到返回空串。

    >>> image_tag('xxxx/release/auth:v2.3.0.0_2026120300')
    'v2.3.0.0_2026120300'
    >>> image_tag('registry.local:5000/release/auth:v1')
    'v1'
    >>> image_tag('xxxx/release/auth')
    ''

    ★ 不能直接 `rsplit(':', 1)` —— `registry.local:5000/...` 里第一个冒号属于端口，
      所以先按 `/` 切最后一段，再看那一段里有没有冒号。
    """
    s = (image or '').strip()
    if not s:
        return ''
    tail = s.rsplit('/', 1)[-1]
    if ':' not in tail:
        return ''
    return tail.split(':', 1)[1].strip()


def find_duplicate_services(items):
    """返回重复出现的服务名列表（保持首次出现顺序）。

    ★ 只做"检测"不做"去重"：静默丢弃一行比报错危险得多 ——
      用户会以为保存成功了，实际少了一条。
    """
    seen, dup = set(), []
    for it in items or []:
        name = clean_text((it or {}).get('service_name'), SERVICE_NAME_MAX)
        if not name:
            continue
        if name in seen and name not in dup:
            dup.append(name)
        seen.add(name)
    return dup


def _fmt_dt(value):
    if value is None:
        return ''
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value)


def build_manifest_payload(version, items):
    """组装给部署脚本用的「一份完整记录」。

    入参一律是 **dict 列表**（不是 ORM 对象），保证可离线测试。

    排序键：`(sort, id)` ——
    ★ 必须带 `id` 兜底。只按 `sort` 排时，若两条 sort 相同，Python 的排序
      虽然稳定，但数据库返回顺序不保证；同一版本两次请求可能给出不同顺序，
      "看起来能跑、偶尔对不上"是最难查的那类问题。
    """
    v = version or {}
    rows = []
    for it in (items or []):
        it = it or {}
        rows.append({
            'service_name': clean_text(it.get('service_name'), SERVICE_NAME_MAX),
            'image': clean_text(it.get('image'), IMAGE_MAX),
            'image_tag': image_tag(it.get('image')),
            'sql_version': clean_text(it.get('sql_version'), SQL_VERSION_MAX),
            'config_version': clean_text(it.get('config_version'), CONFIG_VERSION_MAX),
            'is_changed': bool(it.get('is_changed')),
            '_sort': int(it.get('sort') or 0),
            '_id': int(it.get('id') or 0),
        })
    rows.sort(key=lambda r: (r['_sort'], r['_id']))

    changed = sum(1 for r in rows if r['is_changed'])
    for r in rows:
        r.pop('_sort', None)
        r.pop('_id', None)

    return {
        'version_no': normalize_version_no(v.get('version_no')),
        'release_date': _fmt_dt(v.get('release_date')),
        'operator': clean_text(v.get('operator'), 64),
        'status': clean_text(v.get('status'), 20),
        'note': (v.get('note') or '').strip(),
        'total': len(rows),
        'changed': changed,
        'unchanged': len(rows) - changed,
        'items': rows,
    }


def build_copy_rows(source_items):
    """「从其他版本复制」时要写入的行。

    ★ 复制出来一律 `is_changed=False`：复制的是**基线**，不是变更。
      用户改哪几个，哪几个才该被标成变更。如果复制时保留原值的
      `is_changed`，就会出现"我什么都没改，台账却显示 8 个服务变更了"。
    """
    out = []
    for i, it in enumerate(source_items or []):
        it = it or {}
        out.append({
            'service_name': clean_text(it.get('service_name'), SERVICE_NAME_MAX),
            'image': clean_text(it.get('image'), IMAGE_MAX),
            'sql_version': clean_text(it.get('sql_version'), SQL_VERSION_MAX),
            'config_version': clean_text(it.get('config_version'), CONFIG_VERSION_MAX),
            'is_changed': False,
            'sort': i + 1,
        })
    return out
