# 评审报告｜PR 评审：安全基础设施标准库替换（AES-256-GCM 与 PyJWT）（2026-12）

> 评审日期：2026-12-28 · 评审方式：代码评审 + 全量门禁 + 评测回归 · 评审范围：`providers/crypto.py`、`providers/store.py`、`auth/tokens.py`、`requirements.txt`、`pyproject.toml` 及相关测试与文档

## 一、背景与动机

项目早期以「核心依赖最小化」为原则，自研了两处通用安全基础设施：

1. `providers/crypto.py`：手写 HKDF-SHA256 + HMAC-SHA256 计数器模式流加密 + Encrypt-then-MAC（`enc1$` 格式）；
2. `auth/tokens.py`：手写 Base64URL 拼接与 HMAC-SHA256 签名的 HS256 JWT。

这两处实现本身通过了既有测试，但属于通用密码学原语：自研的收益仅是少引入依赖，代价是需要长期自行证明构造正确性，且在安全评审中易被质疑「不应自研密码学」。本次改动将通用原语交给社区广泛审计的标准库（`cryptography` 与 `PyJWT`），业务语义与安全边界保持不变。

## 二、改动范围与原子提交

| 提交 | 类型 | 范围 |
| --- | --- | --- |
| `8bef1b1` | `refactor(providers)` | API Key 落盘加密改用 `cryptography` AES-256-GCM（`enc2$`），保留旧 `enc1$` 解密迁移；新增 `cryptography>=51.0,<52` |
| `31e7149` | `refactor(auth)` | JWT 签发/验签改用 PyJWT（固定 HS256），过期与生效时间做强类型与时钟校验；新增 `PyJWT>=2.15,<3` |

文档同步：`docs/guides/configuration.md`、`docs/guides/api.md`、`docs/guides/security.md`（顺带修正 `jti` 只生成追踪、不做吊销校验的过度表述）。

## 三、兼容性设计（重点核查项）

1. **落盘 Key 无损迁移**
   - 新格式 `enc2$<nonce_hex>$<ciphertext_hex>`，nonce 12 字节随机生成（`secrets.token_bytes`），认证标签由 AESGCM 内置产生。
   - `AAD` 固定为 `dataagent.providers.apikey/v2`，限定密文用途，防跨上下文重放。
   - `normalize_master` 仍为 SHA-256 32 字节摘要（`master: bytes` 签名未变），调用方 `ProviderStore._key()` 零改动。
   - `is_encrypted` 同时识别 `enc1$` 与 `enc2$`，避免旧密文被误判为「历史明文」而二次加密。
   - `ProviderStore._decrypt_all` 识别旧 `enc1$` 置迁移标志：先按旧算法解密到内存明文，再由 `_save` 以 `enc2$` 原子替换写回（明文 Key 同样照旧迁移）。
2. **JWT 行为兼容**
   - `create_token` / `decode_token` 函数签名完全不变，既有调用方（`web/api.py`、`auth/gateway.py`）零改动。
   - 时钟注入参数 `now` 保留（测试与确定性场景依赖），故 `exp` / `nbf` 用 `options={"verify_exp": False, "verify_nbf": False, "verify_iat": False}` 关闭 PyJWT 内置时钟比较后自行强类型校验；`exp` 强制 `int`（显式排除 `bool` 与字符串，防 PyJWT 默认 `int()` 转换带来的降级绕过）。
   - 异常契约保持：签名失败报「签名」、过期报「过期」、签发者报「签发者」、受众报「受众」，统一包装为 `TokenError`，`auth/gateway.py` 照旧转为 `AuthenticationError`。
   - 存量已签发令牌 TTL 仅 1 小时，HS256 算法与载荷结构不变（PyJWT 编码格式与原实现兼容），正常重启服务后旧令牌在有效期内仍可验签，无需强制全员重新登录。
3. **安全边界未放宽**
   - `algorithms=["HS256"]` 固定白名单，拒绝 `alg=none` 与算法混淆（新增测试覆盖）。
   - `principal` 与 `role` 仍由服务端 `IdentityStore` 每次重新映射，不信任令牌载荷。

## 四、门禁实测结果

| 检查项 | 命令 | 结果 |
| --- | --- | --- |
| 格式检查 | `black --check .` | PASS（296 文件无改动） |
| 静态检查 | `ruff check .` | PASS |
| 文档链接 | `python scripts/check_docs_links.py` | PASS（相对链接与 docs 引用失效均为 0） |
| 全量测试 | `python -m pytest -q`（独立 `--basetemp`） | **1587 passed, 28 skipped**（383.58s） |
| Golden 评测（oracle） | `python -m eval.eval_runner` | 31/31 通过（契约 31/31、快照 31/31） |
| Golden 评测（agent） | `python -m eval.eval_runner --pipeline agent` | 31/31 通过（无 Key 走规则兜底） |
| 意图路由评测 | `python -m eval.intent_eval` | 15/15 通过 |

parity 说明：本次改动不涉及 SQL 编译、方言渲染或执行引擎，且本地未启动 MySQL / PostgreSQL / ClickHouse / Hive 服务，28 个 skipped 中包含非 DuckDB parity 用例（本地无服务自动跳过）与默认关闭的 live LLM 用例。四个真实容器 parity 由 PR 上的 CI `*-parity` job 执行。

## 五、已知限制与后续建议

1. `PyJWT` 2.15 对长度不足 32 字节的 HMAC 密钥发出 `InsecureKeyLengthWarning`（测试使用短口令如 `"secret"` 触发 75 条警告）。本次未屏蔽该警告；生产部署的 `AUTH_JWT_SECRET` 按 README 指引使用 `secrets.token_hex(32)` 生成（64 个 hex 字符，32 字节熵）即满足强度要求。
2. 为迁移保留的旧 `enc1$` 解密函数（`_decrypt_legacy_enc1` 等）只解密不加密；未来确认所有用户配置文件完成迁移后可考虑下线。
3. 用户口令哈希仍为 `hashlib.pbkdf2_hmac`（标准算法迭代哈希，非自研密码），不在本次替换范围。
