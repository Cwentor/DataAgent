"""JWT（HS256）签发与校验 —— 基于 PyJWT 标准实现。

P0 安全约束：
- 令牌只携带标准声明与 sub（用户名）；"主体 / 角色"等信息由服务端在每次
  请求时从 IdentityStore 重新映射，绝不信任令牌载荷中的任何主体声明；
- 签名校验与 iss/aud 声明校验交给 PyJWT（固定算法白名单 HS256，杜绝 alg=none
  或算法降级混淆）；过期与生效时间基于可注入时钟 ``now`` 做强类型检查；
- 令牌只能由持有 AUTH_JWT_SECRET 的服务端签发，客户端无法伪造。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import jwt

from auth.errors import TokenError

_ALG = "HS256"
# exp / nbf 由下方结合 now 参数做确定性强类型校验，故关闭 PyJWT 内置时钟比较
_VERIFY_OPTIONS = {"verify_exp": False, "verify_nbf": False, "verify_iat": False}


def create_token(
    subject: str,
    secret: str,
    *,
    issuer: str,
    audience: str,
    ttl_seconds: int,
    now: float | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    """签发一个 HS256 JWT（PyJWT）。

    - subject：用户名（sub），服务端后续据此从身份库映射 principal；
    - extra：可选附加声明（如 session_id 关联），不承载权限。
    """
    ts = int(now if now is not None else time.time())
    payload: dict[str, Any] = {
        "sub": subject,
        "iss": issuer,
        "aud": audience,
        "iat": ts,
        "nbf": ts,
        "exp": ts + ttl_seconds,
        "jti": uuid.uuid4().hex,
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, secret, algorithm=_ALG)


def decode_token(
    token: str,
    secret: str,
    *,
    issuer: str,
    audience: str,
    now: float | None = None,
) -> dict[str, Any]:
    """校验并解码 JWT；任何不合法处抛 TokenError（拒绝而非放行）。

    返回的 claims 仅用于读取 sub 等身份标识；principal 映射在网关层重新计算。
    """
    if not isinstance(token, str):
        raise TokenError("令牌格式非法")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[_ALG],
            issuer=issuer,
            audience=audience,
            options=_VERIFY_OPTIONS,
        )
    except jwt.InvalidSignatureError as exc:
        raise TokenError("令牌签名校验失败") from exc
    except jwt.InvalidIssuerError as exc:
        raise TokenError("令牌签发者不匹配") from exc
    except jwt.InvalidAudienceError as exc:
        raise TokenError("令牌受众不匹配") from exc
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("令牌已过期") from exc
    except jwt.ImmatureSignatureError as exc:
        raise TokenError("令牌尚未生效") from exc
    except jwt.MissingRequiredClaimError as exc:
        raise TokenError(f"令牌缺少必需声明: {exc}") from exc
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise TokenError(f"令牌校验失败: {exc}") from exc

    if not isinstance(claims, dict):
        raise TokenError("令牌载荷非法")
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int):
        raise TokenError("令牌过期时间声明非法")
    ts = now if now is not None else time.time()
    if exp <= ts:
        raise TokenError("令牌已过期")
    nbf = claims.get("nbf")
    if nbf is not None and (isinstance(nbf, bool) or not isinstance(nbf, int)):
        raise TokenError("令牌生效时间声明非法")
    if isinstance(nbf, int) and nbf > ts:
        raise TokenError("令牌尚未生效")
    return claims
