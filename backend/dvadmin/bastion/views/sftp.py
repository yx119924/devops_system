# -*- coding: utf-8 -*-
"""文件传输（SFTP）接口 —— 资产管理 → 文件传输。

为什么必须"服务端中转"
----------------------
浏览器不能直连 SSH/SFTP（没有 socket 权限），所以链路只能是::

    浏览器 ──HTTP──> Django ──paramiko/SFTP──> 目标服务器

五条设计取舍
------------
1. **无会话状态**：每个动作（列目录 / 上传 / 下载 / 删除…）各自建立一次 SFTP
   连接，用完即关。不做连接池 —— 文件传输是低频操作，长连接在多 worker 下
   既会泄漏、又会把"某个人的连接"错给另一个人。
2. **权限与 Web SSH 同一道闸门**：``require_access(user, server, credential, 'ssh')``
   —— 资产授权（``ServerGrant``）与凭据档位（``visible_scope``）一起过。
   本模块**不另写一套判定**（全站唯一闸门，见 ``bastion/access.py``）。
3. **接口级权限用 ``IsAuthenticated``**：本模块的 URL 没有登记 MenuButton，
   走 ``CustomPermission`` 会因反查不到按钮而一律 4000（框架固有行为）。
   真正的把关是上面那条 ``require_access``，加上 ``/servers/`` 只返回
   write 级别的在线服务器 —— 没权限的机器根本不会出现在左侧列表里。
4. **下载必须流式**：``StreamingHttpResponse`` + 64KB 分块，不把整文件读进内存
   （GB 级文件读进内存会直接打爆 uvicorn worker；本项目只有 4 个 worker）。
5. **上传不落平台磁盘**：``request.FILES`` 超过 2.5MB 时 Django 落到临时文件，
   ``sftp.putfo`` 直接按块转发，堡垒机侧不留副本。

不支持的操作（刻意）
--------------------
- 目录打包下载：需要服务端递归遍历 + tar 边打边发，风险与体积都大，留作后续；
  当前对目录点击「下载」会给出明确提示。
- 递归删除目录：只删空目录（``rmdir``）。带内容的目录请进目录后逐个删，
  避免"一次误点删掉整棵树"。

大文件（分片 + 断点续传）
-------------------------
单请求上传受两重限制：nginx ``client_max_body_size``（当前 100M）与 Django ASGI
把请求体整包读进内存。所以 >64M 的文件由前端改走分片：

    init（建任务/认领断点） → chunk（按 offset 顺序追加）→ status（查进度）→ finish（推到目标机）

- 分片大小由服务端给（4M / 8M / 16M 按文件大小自适应），前端不写死
- 临时文件在 ``MEDIA_ROOT/transfer/``（与 media 同盘，finish 不用跨盘拷贝），24h 惰性清理
- 断点认领靠「文件名 + 大小 + 修改时间」指纹；浏览器不允许页面自己读本地文件，
  所以刷新后必须重新选同一个文件
- 不建表：上传任务是短生命周期数据，加一张表要手写迁移，收益不值
"""

import json
import logging
import os
import posixpath
import re
import shutil
import stat as stat_lib
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.http import StreamingHttpResponse
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from dvadmin.bastion.access import require_access, writable_server_ids
from dvadmin.bastion.models import Credential
from dvadmin.bastion.ssh_client import open_sftp
from dvadmin.cmdb.models import Server
from dvadmin.utils.json_response import DetailResponse, ErrorResponse

logger = logging.getLogger(__name__)

CHUNK_SIZE = 64 * 1024


# ---------------------------------------------------------------------------
# 参数 / 路径
# ---------------------------------------------------------------------------
def _param(request, key, default=''):
    """GET 取 query，POST 取 body（JSON 与 multipart 都支持）。"""
    if request.method == 'GET':
        return request.query_params.get(key, default)
    return request.data.get(key, default)


def _int_param(request, key):
    raw = _param(request, key)
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValidationError('%s 必须是整数' % key)


def _norm_path(raw, base):
    """把用户传来的路径规范成绝对路径。

    - 空值 → ``base``（首次进入就是远端账号的家目录）
    - 相对路径 → 拼到 ``base`` 下
    - ``..`` → ``normpath`` 归一

    ★ 这里**不做**"禁止跳出家目录"的限制：能登录这台机器的账号本来就能通过
      Web SSH 访问同一批路径，在文件传输上单方面设限只是假安全。
      真正的边界是「哪台机器 + 哪个凭据」，由 ``require_access`` 决定。
    """
    p = (raw or '').strip()
    if not p:
        p = base
    elif not p.startswith('/'):
        p = posixpath.join(base, p)
    return posixpath.normpath(p)


def _join(directory, name):
    return '/' + name if directory == '/' else posixpath.join(directory, name)


def _friendly(exc):
    """把 paramiko / OS 异常翻成运维看得懂的中文。"""
    text = str(exc) or exc.__class__.__name__
    if isinstance(exc, FileNotFoundError):
        return '远端路径不存在'
    if isinstance(exc, PermissionError):
        return '远端账号权限不足（%s）' % text
    lowered = text.lower()
    if 'no such file' in lowered:
        return '远端路径不存在'
    if 'permission denied' in lowered:
        return '远端账号权限不足'
    if 'not a directory' in lowered:
        return '目标不是目录'
    if 'directory not empty' in lowered:
        return '目录非空，请先删除目录内文件'
    # ★ 只认明确的认证失败文案。原来写的是 ``'auth' in lowered`` —— 它会误伤
    #   任何含 auth 的字符串（如 "author"），把普通错误说成认证失败。
    if ('authentication failed' in lowered or 'auth fail' in lowered
            or 'invalid password' in lowered or 'bad authentication type' in lowered):
        return 'SSH 认证失败，请检查凭据'
    if 'timed out' in lowered or 'timeout' in lowered:
        return '连接超时，请检查网络或服务器状态'
    return text


def _load_target(request, server_id=None, credential_id=None):
    """解析 server/credential 并做授权（不建连）。

    分片上传的每个请求都要重新判一次：授权可能在两次分片之间被收回，
    「init 时能传」不等于「10 分钟后还能传」。
    """
    sid = _int_param(request, 'server_id') if server_id is None else server_id
    cid = _int_param(request, 'credential_id') if credential_id is None else credential_id

    server = Server.objects.filter(pk=sid).first()
    if server is None:
        raise ValidationError('服务器不存在或已被删除')
    credential = Credential.objects.filter(pk=cid).first()
    if credential is None:
        raise ValidationError('凭据不存在或已被删除')

    # 资产授权（write）+ 凭据档位，一次判完
    require_access(request.user, server, credential, 'ssh')
    return server, credential


def _connect(server, credential):
    """按已授权的 server/credential 建立 SFTP 连接。"""
    is_key = credential.auth_type == 'private_key'
    try:
        return open_sftp(
            server.ip,
            server.ssh_port or 22,
            credential.username,
            credential.auth_type,
            password=None if is_key else credential.get_password(),
            private_key=credential.get_private_key() if is_key else None,
        )
    except Exception as exc:                                    # noqa: BLE001
        logger.warning('SFTP 连接失败 server=%s(%s): %s', server.hostname, server.ip, exc)
        raise ValidationError('连接服务器失败：%s' % _friendly(exc))


def _open(request):
    """解析 server/credential → 授权 → 建连。失败抛 DRF 异常（统一错误响应）。"""
    server, credential = _load_target(request)
    client, sftp = _connect(server, credential)
    return server, client, sftp


def _close(*objs):
    """关闭任意多个对象（sftp / channel / file），逐个容错，关不掉的忽略。

    用可变参数是因为下载路径要一次关三样：远端文件对象、SFTP 通道、SSH 客户端。
    漏关任何一个都会让 uvicorn 的连接数慢慢涨上去。
    """
    for obj in objs:
        if obj is None:
            continue
        try:
            obj.close()
        except Exception:                                       # noqa: BLE001
            pass


class _SftpView(APIView):
    """所有 SFTP 动作的基类：只验登录，授权在 ``_open`` 里逐次判定。"""

    permission_classes = [IsAuthenticated]


# ---------------------------------------------------------------------------
# 1. 可选服务器（左侧列表）
# ---------------------------------------------------------------------------
class ServerOptionsView(_SftpView):
    """当前用户**可操作**（write 级别）且在线服务器。

    与「命令下发」的 ``dispatch_options`` 同一口径：只读授权的机器不出现，
    避免"能选但点了报错"。
    """

    def get(self, request):
        ids = writable_server_ids(request.user)
        qs = Server.objects.all() if ids is None else Server.objects.filter(pk__in=ids)
        qs = qs.filter(status='online').select_related('idc', 'environment').order_by('hostname')
        data = [
            {
                'id': s.pk,
                'hostname': s.hostname,
                'ip': s.ip,
                'ssh_port': s.ssh_port or 22,
                'os': s.os or '',
                'idc': s.idc.name if s.idc else '',
                'environment': s.environment.name if s.environment else '',
            }
            for s in qs
        ]
        return DetailResponse(data=data, msg='获取成功')


# ---------------------------------------------------------------------------
# 2. 列目录
# ---------------------------------------------------------------------------
class ListDirView(_SftpView):
    def get(self, request):
        server, client, sftp = _open(request)
        try:
            home = sftp.normalize('.')
            path = _norm_path(request.query_params.get('path'), home)
            attrs = sftp.listdir_attr(path)

            entries = []
            for a in attrs:
                is_dir = stat_lib.S_ISDIR(a.st_mode)
                mtime = ''
                if a.st_mtime:
                    try:
                        mtime = datetime.fromtimestamp(a.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
                    except (ValueError, OSError):
                        mtime = ''
                entries.append({
                    'name': a.filename,
                    'path': _join(path, a.filename),
                    'is_dir': is_dir,
                    # 目录不显示大小（SFTP 给的 4096 是块大小，容易误解）
                    'size': 0 if is_dir else int(a.st_size or 0),
                    'mtime': mtime,
                    'mode': stat_lib.filemode(a.st_mode),
                })
            # 目录在前、同类按名称不区分大小写排序（与本地资源管理器一致）
            entries.sort(key=lambda e: (not e['is_dir'], e['name'].lower()))

            parent = posixpath.dirname(path)
            if path == '/':
                parent = ''
            return DetailResponse(data={
                'path': path,
                'parent': parent,
                'home': home,
                'entries': entries,
            }, msg='获取成功')
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 列目录失败 %s:%s %s', server.ip, request.query_params.get('path'), exc)
            return ErrorResponse(msg='读取目录失败：%s' % _friendly(exc))
        finally:
            _close(sftp, client)


# ---------------------------------------------------------------------------
# 3. 下载（流式）
# ---------------------------------------------------------------------------
class DownloadView(_SftpView):
    def get(self, request):
        server, client, sftp = _open(request)
        remote_file = None
        handed_over = False
        try:
            home = sftp.normalize('.')
            path = _norm_path(request.query_params.get('path'), home)
            st = sftp.stat(path)
            if stat_lib.S_ISDIR(st.st_mode):
                raise ValidationError('目录不支持直接下载，请进入目录后选择文件')

            remote_file = sftp.open(path, 'rb')

            def stream():
                try:
                    while True:
                        chunk = remote_file.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        yield chunk
                finally:
                    # ★ 生成器结束时才关连接：StreamingHttpResponse 是惰性的，
                    #   如果在这里之前就 finally 关了 sftp，客户端会拿到 0 字节。
                    _close(remote_file, sftp, client)

            name = posixpath.basename(path) or 'download'
            response = StreamingHttpResponse(stream(), content_type='application/octet-stream')
            # filename* 用 UTF-8 编码，中文文件名才不会变问号
            response['Content-Disposition'] = "attachment; filename*=UTF-8''%s" % quote(name)
            response['Content-Length'] = int(st.st_size or 0)
            response['Cache-Control'] = 'no-store'
            handed_over = True
            return response
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 下载失败 %s:%s %s', server.ip, request.query_params.get('path'), exc)
            return ErrorResponse(msg='下载失败：%s' % _friendly(exc))
        finally:
            # 正常交给流式响应后由 stream() 负责关闭；异常路径在这里收尾
            if not handed_over:
                _close(remote_file, sftp, client)


# ---------------------------------------------------------------------------
# 4. 上传
# ---------------------------------------------------------------------------
class UploadView(_SftpView):
    def post(self, request):
        upload = request.FILES.get('file')
        if upload is None:
            return ErrorResponse(msg='未收到文件（字段名应为 file）')

        server, client, sftp = _open(request)
        try:
            home = sftp.normalize('.')
            directory = _norm_path(_param(request, 'path'), home)
            name = posixpath.basename((upload.name or '').replace('\\', '/')).strip()
            if not name:
                raise ValidationError('文件名不能为空')
            target = _join(directory, name)

            overwrite = str(_param(request, 'overwrite', '0')).lower() in ('1', 'true', 'yes')
            exists = True
            try:
                sftp.stat(target)
            except OSError as exc:
                # paramiko 对"文件不存在"抛的是 errno=2 的 OSError（Python 3 下
                # 具体类型是 FileNotFoundError，但不同版本/后端可能只是 IOError）。
                # 只把 errno=2 当"不存在"，其余（权限、IO 错误）继续向上抛。
                if getattr(exc, 'errno', None) == 2:
                    exists = False
                else:
                    raise
            if exists and not overwrite:
                # 前端据此弹二次确认，确认后带 overwrite=1 重传
                return ErrorResponse(
                    msg='目标目录已存在同名文件「%s」，覆盖请确认后重试' % name,
                    data={'exists': True, 'path': target},
                )

            # file_size 只用于进度回调；给 None 会让部分 paramiko 版本做算术时炸掉
            sftp.putfo(upload, target, file_size=int(getattr(upload, 'size', 0) or 0))
            st = sftp.stat(target)
            return DetailResponse(data={
                'path': target,
                'size': int(getattr(st, 'st_size', 0) or 0),
                'overwritten': exists,
            }, msg='上传成功')
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 上传失败 %s:%s %s', server.ip, _param(request, 'path'), exc)
            return ErrorResponse(msg='上传失败：%s' % _friendly(exc))
        finally:
            _close(sftp, client)


# ---------------------------------------------------------------------------
# 5. 新建目录
# ---------------------------------------------------------------------------
class MkdirView(_SftpView):
    def post(self, request):
        server, client, sftp = _open(request)
        try:
            home = sftp.normalize('.')
            target = _norm_path(_param(request, 'path'), home)
            if target == '/':
                raise ValidationError('不能在根目录上再建根目录')
            sftp.mkdir(target)
            return DetailResponse(data={'path': target}, msg='目录已创建')
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 建目录失败 %s:%s %s', server.ip, _param(request, 'path'), exc)
            return ErrorResponse(msg='新建目录失败：%s' % _friendly(exc))
        finally:
            _close(sftp, client)


# ---------------------------------------------------------------------------
# 6. 重命名
# ---------------------------------------------------------------------------
class RenameView(_SftpView):
    def post(self, request):
        server, client, sftp = _open(request)
        try:
            home = sftp.normalize('.')
            old = _norm_path(_param(request, 'path'), home)
            new_name = (_param(request, 'new_name') or '').strip().replace('\\', '/')
            if not new_name or '/' in new_name:
                raise ValidationError('新名称不能为空，也不能包含 /')
            if old == '/':
                raise ValidationError('不能重命名根目录')
            target = _join(posixpath.dirname(old), new_name)
            sftp.rename(old, target)
            return DetailResponse(data={'path': target}, msg='重命名成功')
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 重命名失败 %s:%s %s', server.ip, _param(request, 'path'), exc)
            return ErrorResponse(msg='重命名失败：%s' % _friendly(exc))
        finally:
            _close(sftp, client)


# ---------------------------------------------------------------------------
# 7. 删除（文件 / 空目录）
# ---------------------------------------------------------------------------
class DeleteView(_SftpView):
    def post(self, request):
        server, client, sftp = _open(request)
        try:
            home = sftp.normalize('.')
            target = _norm_path(_param(request, 'path'), home)
            if target == '/':
                raise ValidationError('不能删除根目录')

            st = sftp.stat(target)
            if stat_lib.S_ISDIR(st.st_mode):
                sftp.rmdir(target)          # 非空目录会抛错，_friendly 会翻成友好提示
            else:
                sftp.remove(target)
            return DetailResponse(data={'path': target}, msg='删除成功')
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 删除失败 %s:%s %s', server.ip, _param(request, 'path'), exc)
            return ErrorResponse(msg='删除失败：%s' % _friendly(exc))
        finally:
            _close(sftp, client)


# ===========================================================================
# 8~11. 分片上传（大文件 + 断点续传）
# ===========================================================================
# 为什么不直接把 nginx 上限调大：
#   单请求传 600M 要同时付四笔账 —— nginx 整份缓冲落盘、Django(ASGI) 整包读进内存、
#   中间件再解析一遍、断网从头再来。分片后每片 4~16M，这四笔全部消失，
#   而且天然支持续传与磁盘预检。
#
# 状态全部落在 **宿主机文件** 上（.part + .json 侧车），不建表：
#   本项目手写迁移踩过坑（铁律：手写迁移要比属性），而上传任务是短生命周期数据，
#   24h 惰性清理即可，不值得为它加一张表。
#   代价：多 worker 并发下没有 DB 级事务，靠「同一 upload_id 的顺序写 + 文件锁」保证。
DEFAULT_MAX_UPLOAD = 50 * 1024 ** 3        # 单文件上限 50G，可用 settings.SFTP_UPLOAD_MAX_SIZE 覆盖
DEFAULT_UPLOAD_TTL = 24 * 3600             # 24h 无活动即清理
MIN_FREE_MARGIN = 512 * 1024 ** 2          # 预留 512M，别把盘写满
_UID_RE = re.compile(r'^[0-9a-f]{32}$')

try:
    import fcntl                            # noqa: F401  （Linux 才有；Windows 本地跑测试时降级为不加锁）
except ImportError:                         # pragma: no cover
    fcntl = None


def _human_size(size):
    value = float(size or 0)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if value < 1024 or unit == 'TB':
            return ('%d %s' % (value, unit)) if unit == 'B' else ('%.1f %s' % (value, unit))
        value /= 1024


def _transfer_dir():
    """分片临时目录：必须与 MEDIA_ROOT 同盘（否则 finish 时多一次跨盘拷贝）。

    ★ MEDIA_ROOT 在本项目是**相对值** ``"media"``（settings.py:200），相对路径会随
      进程 CWD 漂移 —— 必须锚到 BASE_DIR，否则容器里是 /backend/media、别处可能
      变成另一个目录，两边对不上（铁律 #8：上传落盘与回读必须同一路径口径）。
    """
    root = Path(settings.BASE_DIR) / settings.MEDIA_ROOT / 'transfer'
    root.mkdir(parents=True, exist_ok=True)
    return root


def _meta_path(upload_id):
    return _transfer_dir() / ('%s.json' % upload_id)


def _part_path(upload_id):
    return _transfer_dir() / ('%s.part' % upload_id)


def _read_meta(upload_id):
    """读任务元信息；upload_id 非法（防目录穿越）或不存在 → None。"""
    if not upload_id or not _UID_RE.match(str(upload_id)):
        return None
    path = _meta_path(upload_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _write_meta(meta):
    _meta_path(meta['upload_id']).write_text(
        json.dumps(meta, ensure_ascii=False), encoding='utf-8')


def _cleanup_expired(ttl=None):
    """惰性清理：init / status 时顺手删掉过期任务与孤儿分片。

    刻意不引 celery：临时文件清理是"错过一次也无所谓"的活，挂在请求上足够，
    而且 celery 镜像里没有 paramiko（本项目已知），不该为清理再动镜像。
    """
    ttl = int(ttl or getattr(settings, 'SFTP_UPLOAD_TTL', DEFAULT_UPLOAD_TTL))
    now = time.time()
    for meta_file in _transfer_dir().glob('*.json'):
        try:
            updated = float(json.loads(meta_file.read_text(encoding='utf-8')).get('updated') or 0)
        except (OSError, ValueError):
            try:
                updated = meta_file.stat().st_mtime
            except OSError:
                continue
        if now - updated <= ttl:
            continue
        uid = meta_file.stem
        for path in (_meta_path(uid), _part_path(uid)):
            try:
                path.unlink()
            except OSError:
                pass
    # 只有 .part 没有 .json 的孤儿（进程被杀在建 meta 之前）
    for part in _transfer_dir().glob('*.part'):
        try:
            if _meta_path(part.stem).exists() or now - part.stat().st_mtime <= ttl:
                continue
            part.unlink()
        except OSError:
            pass


def _chunk_size_for(size):
    """分片大小随文件大小自适应。

    4M 抗丢包最好，但 10G 就是 2560 次请求，每次都要过 JWT 查库 + 中间件 + DRF，
    固定开销会累积；16M 仍远低于 nginx 100M 上限，单片失败重传也可接受。
    """
    if size <= 512 * 1024 ** 2:
        return 4 * 1024 ** 2
    if size <= 8 * 1024 ** 3:
        return 8 * 1024 ** 2
    return 16 * 1024 ** 2


def _find_task(user_id, server_id, directory, name, size, fingerprint):
    """按「人 + 机器 + 目录 + 文件名 + 大小 + 指纹」找未完成任务（断点续传的认领逻辑）。"""
    for meta_file in _transfer_dir().glob('*.json'):
        try:
            meta = json.loads(meta_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if (int(meta.get('user_id') or 0) != int(user_id)
                or int(meta.get('server_id') or 0) != int(server_id)
                or meta.get('dir') != directory
                or meta.get('name') != name
                or int(meta.get('size') or 0) != int(size)
                or (meta.get('fingerprint') or '') != fingerprint):
            continue
        part = _part_path(meta['upload_id'])
        if not part.is_file():
            continue
        meta['received'] = part.stat().st_size
        return meta
    return None


def _probe_remote(server, credential, directory, name):
    """一次连接同时确认两件事：目标目录存在且是目录、目标文件是否已存在。

    放在 init 而不是 finish：传了 10G 才发现目录写错/要覆盖，是最贵的失败。
    """
    client, sftp = _connect(server, credential)
    try:
        try:
            st = sftp.stat(directory)
        except OSError as exc:
            if getattr(exc, 'errno', None) == 2:
                raise ValidationError('目标目录不存在：%s' % directory)
            raise
        if not stat_lib.S_ISDIR(st.st_mode):
            raise ValidationError('目标路径不是目录：%s' % directory)
        try:
            sftp.stat(_join(directory, name))
            return True
        except OSError as exc:
            if getattr(exc, 'errno', None) == 2:
                return False
            raise
    finally:
        _close(sftp, client)


class UploadInitView(_SftpView):
    """开始/恢复一次分片上传。

    两种结局：
      · 命中未完成任务 → 返回已有 ``upload_id`` 与 ``received``（浏览器刷新后也能续）
      · 新建任务 → 返回新 id、``received=0``、以及**服务端建议的分片大小**

    同名覆盖检查放在这里而不是 finish：传了 10G 才发现要覆盖，是最贵的失败。
    """

    def post(self, request):
        server, credential = _load_target(request)
        size = _int_param(request, 'size')
        directory = (_param(request, 'path') or '').strip() or '/'
        name = posixpath.basename((_param(request, 'name') or '').replace('\\', '/')).strip()

        if not name:
            raise ValidationError('文件名不能为空')
        if size <= 0:
            raise ValidationError('文件大小必须大于 0')
        if not directory.startswith('/'):
            raise ValidationError('目标目录必须是绝对路径')
        directory = posixpath.normpath(directory)

        max_size = int(getattr(settings, 'SFTP_UPLOAD_MAX_SIZE', DEFAULT_MAX_UPLOAD))
        if size > max_size:
            return ErrorResponse(msg='文件超过单次上传上限（%s）' % _human_size(max_size))

        fingerprint = (_param(request, 'fingerprint') or '').strip() or ('%s|%s' % (name, size))
        overwrite = str(_param(request, 'overwrite', '0')).lower() in ('1', 'true', 'yes')

        _cleanup_expired()

        task = _find_task(request.user.id, server.pk, directory, name, size, fingerprint)
        if task:
            return DetailResponse(data={
                'upload_id': task['upload_id'],
                'received': task['received'],
                'chunk_size': _chunk_size_for(size),
                'resumed': True,
            }, msg='已恢复上次未完成的上传')

        # 无论是否覆盖，都先探一次：目录不存在要在"开始传之前"就失败
        try:
            remote_exists = _probe_remote(server, credential, directory, name)
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 检查目标失败 %s:%s %s', server.ip, directory, exc)
            return ErrorResponse(msg='检查目标目录失败：%s' % _friendly(exc))

        if remote_exists and not overwrite:
            return ErrorResponse(
                data={'exists': True, 'path': _join(directory, name)},
                msg='目标目录已存在同名文件「%s」，覆盖请确认后重试' % name)

        free = shutil.disk_usage(str(_transfer_dir())).free
        if free < size + MIN_FREE_MARGIN:
            return ErrorResponse(msg='堡垒机临时空间不足：本次需要 %s，当前可用 %s'
                                     % (_human_size(size + MIN_FREE_MARGIN), _human_size(free)))

        upload_id = uuid.uuid4().hex
        _part_path(upload_id).touch()
        now = time.time()
        _write_meta({
            'upload_id': upload_id,
            'user_id': request.user.id,
            'server_id': server.pk,
            'credential_id': credential.pk,
            'dir': directory,
            'name': name,
            'size': size,
            'fingerprint': fingerprint,
            'created': now,
            'updated': now,
        })
        return DetailResponse(data={
            'upload_id': upload_id,
            'received': 0,
            'chunk_size': _chunk_size_for(size),
            'resumed': False,
        }, msg='可以开始上传')


class UploadChunkView(_SftpView):
    """追加一个分片。

    ★ 只接受**严格顺序**：``offset`` 必须等于当前已收字节数，否则回传真实
      ``received`` 让前端对齐。允许乱序就得维护空洞位图，复杂度不值当；
      而浏览器侧本来就是串行发片的。
    """

    def post(self, request):
        upload_id = _param(request, 'upload_id')
        offset = _int_param(request, 'offset')
        meta = _read_meta(upload_id)
        if meta is None:
            return ErrorResponse(msg='上传任务不存在或已过期，请重新上传')

        if int(meta.get('user_id') or 0) != request.user.id:
            raise PermissionDenied('无权操作该上传任务')

        # 每个分片都重新判一次授权：传 10G 的过程中权限可能被收回
        server, credential = _load_target(request, meta.get('server_id'), meta.get('credential_id'))

        chunk = request.FILES.get('chunk')
        if chunk is None:
            return ErrorResponse(msg='未收到分片（字段名应为 chunk）')

        part = _part_path(upload_id)
        if not part.is_file():
            return ErrorResponse(msg='分片文件已丢失，请重新上传')

        try:
            # 文件锁防止同一任务的并发分片互相覆盖；with 退出即关闭 + 自动释放锁
            with open(part, 'r+b') as fp:
                if fcntl is not None:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
                current = fp.seek(0, os.SEEK_END)
                if offset != current:
                    return ErrorResponse(
                        data={'received': current, 'total': meta.get('size')},
                        msg='分片位置不一致，已对齐到 %d 字节' % current)
                fp.write(chunk.read())
                fp.flush()
                received = fp.tell()
        except OSError as exc:
            logger.warning('SFTP 分片落盘失败 %s: %s', upload_id, exc)
            return ErrorResponse(msg='分片写入失败：%s' % _friendly(exc))

        meta['received'] = received
        meta['updated'] = time.time()
        _write_meta(meta)
        return DetailResponse(data={'received': received, 'total': meta.get('size')}, msg='分片已接收')


class UploadStatusView(_SftpView):
    """查询任务进度（刷新页面后前端用它/``init`` 对齐断点）。"""

    def get(self, request):
        upload_id = request.query_params.get('upload_id')
        meta = _read_meta(upload_id)
        if meta is None:
            return ErrorResponse(msg='上传任务不存在或已过期')
        if int(meta.get('user_id') or 0) != request.user.id:
            raise PermissionDenied('无权查看该上传任务')

        _cleanup_expired()

        part = _part_path(upload_id)
        received = part.stat().st_size if part.is_file() else 0
        total = int(meta.get('size') or 0)
        return DetailResponse(data={
            'upload_id': upload_id,
            'received': received,
            'total': total,
            'status': 'ready' if received >= total else 'uploading',
            'chunk_size': _chunk_size_for(total),
        }, msg='获取成功')


class UploadFinishView(_SftpView):
    """收尾：把临时文件推到目标机。

    这一步是「堡垒机 → 目标机」的第二跳，通常比浏览器上传快得多（内网）；
    推失败**不要重传浏览器侧** —— 临时文件还在，重试 finish 即可。
    """

    def post(self, request):
        upload_id = _param(request, 'upload_id')
        meta = _read_meta(upload_id)
        if meta is None:
            return ErrorResponse(msg='上传任务不存在或已过期，请重新上传')
        if int(meta.get('user_id') or 0) != request.user.id:
            raise PermissionDenied('无权操作该上传任务')

        server, credential = _load_target(request, meta.get('server_id'), meta.get('credential_id'))

        part = _part_path(upload_id)
        if not part.is_file():
            return ErrorResponse(msg='分片文件已丢失，请重新上传')
        received = part.stat().st_size
        total = int(meta.get('size') or 0)
        if received != total:
            return ErrorResponse(data={'received': received, 'total': total},
                                 msg='文件尚未上传完整（%s / %s），请继续上传'
                                     % (_human_size(received), _human_size(total)))

        directory = meta.get('dir') or '/'
        target = _join(directory, meta.get('name'))
        client, sftp = _connect(server, credential)
        try:
            st = sftp.stat(directory)
            if not stat_lib.S_ISDIR(st.st_mode):
                raise ValidationError('目标路径不是目录：%s' % directory)
            with open(part, 'rb') as fp:
                sftp.putfo(fp, target, file_size=total)
            remote_stat = sftp.stat(target)
            if int(getattr(remote_stat, 'st_size', 0) or 0) != total:
                return ErrorResponse(msg='远端写入不完整（%s / %s），请重试一次'
                                         % (_human_size(getattr(remote_stat, 'st_size', 0)),
                                            _human_size(total)))
        except ValidationError:
            raise
        except Exception as exc:                                # noqa: BLE001
            logger.warning('SFTP 收尾推送失败 %s -> %s: %s', server.ip, target, exc)
            return ErrorResponse(msg='写入目标机失败：%s（可重试完成，无需重新上传）' % _friendly(exc))
        finally:
            _close(sftp, client)

        for path in (part, _meta_path(upload_id)):
            try:
                path.unlink()
            except OSError:
                pass
        return DetailResponse(data={'path': target, 'size': total}, msg='上传完成')
