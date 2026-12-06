# 技术规格契约 (`dental_implant_recall`)

## 1. 三路异构召回与规格归一契约

- **品牌与规格词法路 (`fixture_lex_channel`)**：通过正则将 `Ø4.1x10mm` / `4.1*10` 统一映射为 `d41_l10`，再基于连通分量图 (`SpecAliasGraph`) 将中英文品牌简写（`Straumann BLT` <-> `士卓曼骨水平`）归并至字典序最小代表元，保证输入顺序无关性。
- **锥度与骨密度几何路 (`taper_spec_channel`)**：采用直径差与长度差高斯 RBF 核结合骨质分级（`D1..D4`）及锥形/内六角接口族兼容性计算物理匹配分。
- **诊所历史亲和路 (`clinic_hist_channel`)**：使用经验贝叶斯平滑成功率和对数全球销量先验估计诊所偏好的种植体亲和度，冷启动诊所平滑退化至全局先验；查询受 `clinic_hist_timeout_ms` 延迟预算约束，超时抛 `ChannelTimeout`。

## 1.1 通道缺路降级与暂停契约

- **缺路识别**：诊所历史偏好通道超时或强制下线时，引擎以 `ChannelHealth` 标记该路 `available=False`；RRF 融合仅在剩余通道上按 `channel_blend` 重归一权重，缓存键并入通道签名，降级拓扑不得复用完整拓扑的融合/纠偏缓存。
- **按剩余候选裁定**：`degrade_gate` 以剩余锥度几何路候选同时校验解剖匹配（几何分 ≥ `degraded_min_geometry_score`、骨质兼容、接口族兼容）与可采证照（未被 NMPA 门禁剔除）——全部满足才出 **降级单**（`DEGRADED_SINGLE`，仅保留 `reserved_candidate` 单件）；无一满足或锥度几何路同时缺路则 **暂停**（`PAUSED`，零可采单元）。
- **不得冒充完整清单**：降级单/暂停均置 `complete_list_confidence=false`，审计 `partition_conserved=false`，并在 `missing_basis` 逐项写明缺路通道、失败码、预算/实际耗时与"该路独有偏好无法复核"。
- **重试幂等**：`audit_ref` 由结算内容（查询、诊所、台账世代、门禁状态、可采/剔除集合、降级状态与缺路集合、reason_code）派生，不含 `logged_ts`；`veto_exclusions` 以 `audit_ref` 为主键 `INSERT OR REPLACE`，恢复后的重试不重复累计同一审计。

## 2. NMPA 注册证效期门禁与版本传播契约

- **确定性严重度优先级**：`RECALLED_BATCH > CERT_EXPIRED > SCOPE_MISMATCH > COLD_STORAGE_HOLD`，在多条违规并发触发时输出完全确定的主拦截码。
- **SQLite WAL 乐观锁**：`publish_cert_epoch_wal` 在 `BEGIN IMMEDIATE` 中比对 `expected_optimistic_ver`，并生成绑定台账规则的 SHA-256 `config_hash`。
- **跨模块缓存失效**：`implant_rrf_merger` 与 `dental_ips_debiaser` 的缓存键均绑定 `config_hash`，注册证过期或吊销升版后自动失效旧缓存。

## 3. 标准化融合、IPS 纠偏与指标安全契约

- **中心化方差标准化**：先求均值中心化差值 `d = x - mu`，再算方差 `sum(d^2) / N`，分母取 `sqrt(max(var, 0) + eps)`，防止 `1e5` 大偏置相消和零方差除零。
- **异构融合与稳定 Softmax**：采用平滑参数 `k=25` 的 RRF 结合标准化得分，并使用最大值平移 Softmax，保证极端 ±500 分值无 `NaN/Inf`。
- **Gamma 截断 IPS 纠偏**：`ips_multiplier = (1 / max(propensity, floor)) ** ips_gamma`（归一化），恢复深坑位高临床评分种植体曝光。
- **空集安全指标**：合规列表或相关标签为空时显式记录 `empty_compliant_count` 并返回 `NO_COMPLIANT_FIXTURES`。
