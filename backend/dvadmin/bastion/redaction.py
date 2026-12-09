"""Mask credential-like values before the framework saves operation logs."""
import json
import re

# 键名特征：命中则**只抹值、保留键名** —— 让审计仍看得出「这里原本有个口令字段」。
# ★ 参照 `dvadmin/aiagent/desensitize.py` 的 `_KEY_HINT`，但**刻意不去照抄**：
#   那是「内容外发给大模型」的脱敏，取向是宁可多抹；本文件服务于**内部审计**，
#   取向是「秘密抹掉、其余可追溯」。两者诉求不同，词表就该不同。
#   旧版只有 password|passwd|secret|token|authorization|cookie|private.?key|webhook，
#   漏掉 api_key / passphrase / access_key —— 其中 api_key 是 AI 渠道 Key，
#   在请求体里是**明文**（加密发生在 serializer 层，晚于本钩子）。
# ★ 有三处**故意**比 `_KEY_HINT` 窄，每处都是为了保住审计可读性：
#   ① 不收录 `credential`：它的值是凭据 id/名称（非秘密），整块抹掉会让
#      「改了哪个凭据、用哪个账号」也消失，而那正是审计要的；密码在其子字段
#      `password` / `private_key` 上，仍会被抹。
#   ② `auth` 收窄为 `authorization`：裸 `auth` 会命中 `auth_type`（值为
#      password/private_key），把「认证方式」抹成 [REDACTED]，无意义。
#   ③ 不用裸 `key`：会把菜单 key、配置项 key 一起抹掉，审计反而不可读。
SENSITIVE = re.compile(
    r'pass(?:word|wd)?|passphrase|pwd|secret|token|'
    r'api[_-]?key|access[_-]?key|private[_-]?key|'
    r'authorization|cookie|webhook',
    re.I,
)


def redact(value):
    if isinstance(value, dict):
        return {key: '[REDACTED]' if SENSITIVE.search(str(key)) else redact(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        if 'PRIVATE KEY-----' in value:
            return '[REDACTED]'
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return value
        if isinstance(parsed, (dict, list)):
            return json.dumps(redact(parsed), ensure_ascii=False)
    return value


def redact_operation_log(sender, instance, **kwargs):
    if sender._meta.db_table != 'dvadmin_system_operation_log':
        return
    # ★ 2026-12-09 改：不再把三列**整列**抹成 [REDACTED]。
    #   旧行为（`setattr(instance, field, '[REDACTED]')`）让「请求参数 / 返回信息 /
    #   操作说明」对审计完全失效 —— 只能回答「谁·何时·哪个模块·什么方法·成功否」，
    #   回答不了「改了什么」，而后者才是审计要的。实测后果：新建静默规则这类操作
    #   在日志里只剩一条光秃秃的路径。
    #   改为**逐字段脱敏**：键名命中 SENSITIVE 才抹值，业务参数原样保留。
    # ★ 仍然用 hasattr 而不是判空：模型的字段描述符对未赋值属性存在但值为 None，
    #   redact(None) 原样返回 None，无害；这里的 hasattr 只是防非模型对象。
    for field in ('request_body', 'json_result', 'request_msg'):
        if hasattr(instance, field):
            setattr(instance, field, redact(getattr(instance, field)))
    # ★ request_path 可能为 None：ApiLoggingMiddleware.process_view 只填了
    #   request_modular 就直接 save()，而 hasattr() 对未赋值的模型字段**恒为真**
    #   （字段值是 None），所以不能拿 hasattr 当"有值"来判断。
    #   对 None 调 .split() 会抛 AttributeError，把**每一个 POST/PUT/DELETE 请求**
    #   （包括登录）变成 500，平台整体不可用。先判类型再切。
    path = getattr(instance, 'request_path', None)
    if isinstance(path, str):
        instance.request_path = path.split('?', 1)[0]
