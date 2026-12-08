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
"""

import logging
import posixpath
import stat as stat_lib
from datetime import datetime
from urllib.parse import quote

from django.http import StreamingHttpResponse
from rest_framework.exceptions import ValidationError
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


def _open(request):
    """解析 server/credential → 授权 → 建连。失败抛 DRF 异常（统一错误响应）。"""
    server_id = _int_param(request, 'server_id')
    credential_id = _int_param(request, 'credential_id')

    server = Server.objects.filter(pk=server_id).first()
    if server is None:
        raise ValidationError('服务器不存在或已被删除')
    credential = Credential.objects.filter(pk=credential_id).first()
    if credential is None:
        raise ValidationError('凭据不存在或已被删除')

    # 资产授权（write）+ 凭据档位，一次判完
    require_access(request.user, server, credential, 'ssh')

    is_key = credential.auth_type == 'private_key'
    try:
        client, sftp = open_sftp(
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
