# FinPulse 全仓库整改审计报告（基准 852d472）

- 仓库：https://github.com/lilei0918/finpulse
- 分支：main；审计基准：[852d472](https://github.com/lilei0918/finpulse/commit/852d472)
- 日期：2026-12-10；用途：交给本地有仓库访问权限的 AI Agent 直接复核、修复和提交。
- 审计状态：远程固定版本重点源码静态审查，**不是已完成的全仓库运行审计或整改报告**。
- 访问阻塞：本轮实际尝试 `git ls-remote`，执行环境无法解析 github.com；网页可读，但未取得完整本地源码、完整 Git 历史、用户数据库或可运行测试环境。未修改仓库、未执行仓库测试、未创建 Git 提交。
- 证据口径：静态确认表示特定代码行为已读到；不等于实际生产故障已复现。待验证表示尚需沿调用链或实测。以下编号为整改任务，不是已复现 Bug 数量。

## 1. 结论与数量

| 分类 | 数量 |
|---|---:|
| 静态确认的行为、缺陷或设计局限 | 17 |
| 待验证的专项风险/整改任务 | 14 |
| 合计任务 | 31 |
| P0 / P1 / P2 | 12 / 17 / 2 |
| 实际运行复现 | 0（未执行） |
| 已修复 / 已提交 | 0 / 0 |
| 当前测试通过率、性能、完整率 | 未测量 |

**总体决策：先修正数据与安全边界，再做架构收敛和诊断。** V2 已复用既有 K 线库，不能以新增第三套引擎替代问题整改。默认保留原生 Binance 行情、已有修复队列、SQLite、CCXT 适配及 A0/A1 性能优化，具体迁移由证据驱动。先解决 DQ-01~04、06、08、WS-01/03、SEC-01 等可定位问题，同时核查 SEC-02 与 FE-01，不将待验证项当成确定故障。

## 2. 执行规则

以 [AGENTS.md](https://github.com/lilei0918/finpulse/blob/852d472/AGENTS.md) 和 [INDICATOR_PROGRESS.md](https://github.com/lilei0918/finpulse/blob/852d472/docs/INDICATOR_PROGRESS.md) 为准。先执行 git status、git log、git rev-parse 确定实际 HEAD；若已经晚于基准，逐项核对是否已经修复，避免覆盖新提交。保护未提交工作和用户数据；不执行 force push/reset --hard，不发布正式版本，不提交凭据。真实账户只读、模拟/测试网允许交易，禁止新增或解锁正式网写操作。旧 `/api/klines` 数组契约保持兼容；增强信息通过已存在或兼容新增端点提供。保留双语言指标公式、版本、fixture 和增量状态机制。

## 3. 逐项整改记录

每项均包含文件、静态证据或待验证假设、整改方案、复现/验收设计。行号基于指定提交；未定位的模块明确标为待定位。所有测试描述均为**待执行**。


### DQ-01 — P0 · 静态确认

- **定位：** [`app/market_data/engine.py#L104-L150`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/engine.py#L104-L150)
- **问题及影响：** bars() 仅检查最后一根的新鲜度及相邻间隔，未核对请求窗口覆盖率。连续的50根可以满足1500根请求的提前返回条件；缺少显式补齐安排。
- **整改：** 统一窗口评估：根据请求、上市/退市边界、交易日历和原生数据可用性计算 expected_open_times；部分命中允许快速返回但必须显式标记，并将缺口提交现有修复队列；禁止无限回源。
- **复现/验收：** 冻结时钟，Mock 1500根请求及50根新鲜连续数据；断言不得判完整，补偿任务去重；新上市仅50根时按已知可用区间判定，未知上市时间不冒充完整。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-02 — P0 · 静态确认

- **定位：** [`app/market_data/engine.py#L151-L166`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/engine.py#L151-L166)；[`app/kline_db.py#L282-L326`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_db.py#L282-L326)
- **问题及影响：** 最近窗口查询不带收盘及来源元数据，转换层统一赋已收盘并使用通用来源名。内部 Bar 无法忠实保留真实状态。尚未证明所有前端消费者都受影响。
- **整改：** 扩展有界最近窗口查询，保留 source、rank、closed、updated_at；必要时持久化 exchange_event_ts；转换层禁止硬编码。保留旧数组 API，元数据通过现有或新增兼容端点返回。
- **复现/验收：** 临时 SQLite 插入未收盘、REST 已收盘、归档已收盘三类记录，验证读取及转换状态一致；验证收盘重复事件幂等及缓存修正。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-03 — P0 · 静态确认

- **定位：** [`app/main.py#L1311-L1329`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py#L1311-L1329)；[`app/market_data/engine.py#L109-L125`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/engine.py#L109-L125)；[`app/market_data/model.py#L54-L79`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/model.py#L54-L79)
- **问题及影响：** 标的解析失败后放宽来源至其他市场；V2 将非现货统一映射为 futures，并按 native_symbol 查询本地库。存在跨市场/交易所错误命中路径；是否能在当前配置触发需集成验证。
- **整改：** 优先复用 Instrument.identity，使用严格 source/market 匹配；未找到返回明确 unsupported 或进入同市场原生路径；禁止用其他市场补齐。现有 SQLite 键若需扩展，先查写入者并做可逆迁移，无法识别来源的旧记录隔离，不猜测归属。
- **复现/验收：** 同名 Binance spot、USD-M、OKX swap 各返回不同价格；请求每种产品结果互不污染；移除首选来源后不得返回其他产品。覆盖缓存、修复任务、WS 路由。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-04 — P0 · 静态确认

- **定位：** [`app/market_data/engine.py#L130-L166`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/engine.py#L130-L166)；[`app/main.py#L1188-L1229`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py#L1188-L1229)；[`app/main.py#L1325-L1329`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py#L1325-L1329)；[`app/kline_integrity.py#L47-L62`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_integrity.py#L47-L62)
- **问题及影响：** 读取新鲜度、缺口及返回 close time 使用固定时长近似，月/年周期真实边界可不同；1.5倍间隔阈值也不能完整代替时间栅格验证。
- **整改：** 统一使用已有 period_start/expected_next 及市场日历；根据预期时间戳集合识别缺口；不支持周期显式拒绝；加密自然日历与股票交易日历分别处理。
- **复现/验收：** 覆盖2024年2月29日、28/29/30/31天月份、跨年、周一边界及3d锚点；close_ts等于下一真实周期起点减1毫秒（仅适用该交易所定义的连续周期）。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-05 — P1 · 静态确认

- **定位：** [`app/market_data/engine.py#L47-L78`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/engine.py#L47-L78)
- **问题及影响：** Shadow 比较记录双方独有时间戳，却仅依据共同部分存在且字段一致给出 ok。1500对50根仍可能判 ok。字典化还可能隐藏重复项。
- **整改：** 分别计算请求窗口覆盖率、重复率、共同已收盘数据一致率，比较同源同身份同口径；未收盘数据允许按同事件时点比较或独立报告；空窗口不判 ok。
- **复现/验收：** 1500/50根共同值相同应非完整一致；零交集、重复时间戳、字段冲突及未收盘异步更新分别测试。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-06 — P0 · 静态确认

- **定位：** [`app/sources/futures_klines.py#L41-L106`](https://github.com/lilei0918/finpulse/blob/852d472/app/sources/futures_klines.py#L41-L106)
- **问题及影响：** 聚合只累加实际出现的子行；字段缺失会产生 null，但整个子周期缺失时不会自动发现。重复输入可重复累加。函数本身缺少预期子周期栅格检查；调用方是否已防护待审。
- **整改：** 明确 source_interval 和目标桶边界，先去重并验证子周期覆盖、收盘和上市范围；完整桶方可进入权威已收盘历史；不完整桶仅以显式质量返回，安排缺口修复；不得将真零成交误判为缺失。
- **复现/验收：** 目标桶缺中间、缺首尾、重复、乱序、部分上市、当前未收盘等 fixture；修复后 OHLCV 与独立参考聚合完全一致（允许指定浮点误差）。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-07 — P1 · 静态确认

- **定位：** [`app/main.py#L1153-L1186`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py#L1153-L1186)
- **问题及影响：** 独立年度聚合对缺失的子字段跳过累加；在字段混有 null 时可能给出部分总量。代码没有在该函数中验证月份覆盖。生产调用可达性需确认。
- **整改：** 合并或退役独立年度聚合，复用统一的完整性校验与聚合规则；明确数据源年度定义和自然年定义。
- **复现/验收：** 输入12月中的11根、或其中一根 volume=null，不能宣称完整年度成交量；年初上市、跨年及当前年部分数据单独测试。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-08 — P0 · 静态确认

- **定位：** [`app/kline_db.py#L93-L114`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_db.py#L93-L114)
- **问题及影响：** UPSERT 对已有未收盘根无条件允许新输入覆盖；对已收盘根采用来源等级及本地更新时间。规则不含交易所事件时间，因此不能在数据库层防止晚到的旧快照回退；上游防护需验证。
- **整改：** 在同一序列明确 event_ts、sequence、finality 与来源权威规则；未收盘旧事件拒绝，已收盘不得退回开放；官方修订允许按独立版本规则覆盖。staging 与 SQL 共享一致仲裁函数/规则。
- **复现/验收：** 临时库按新→旧→收盘→晚到旧开放→官方历史修订顺序写入，验证最后状态及 revision；覆盖重启、并发 flush 和相同事件重放。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-09 — P1 · 静态确认

- **定位：** [`app/kline_db.py#L96-L114`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_db.py#L96-L114)
- **问题及影响：** 更新整行时可将旧记录已有的可选字段覆盖为 null；是否影响目前权威写入路径取决于输入来源。盲目 COALESCE 也可能拼接不同版本的数据。
- **整改：** 定义核心 OHLCV 原子一致性和可选字段合并规则；只有同一身份、统计区间、兼容版本及单位可补列；冲突时保留原始证据并标记质量，重新获取权威完整记录。
- **复现/验收：** 同级或更高 rank 输入缺 quote_volume/trades/taker 字段；不得无标记丢失或拼接不兼容字段；官方明确更正为 null 的情况单独验证。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-10 — P1 · 静态确认

- **定位：** [`app/kline_db.py#L40-L84`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_db.py#L40-L84)
- **问题及影响：** bars 主键含 market 但无 exchange；shards 主键也未区分 market。当前是否只用于 Binance futures 待验证；如果用于现货或更多来源，存在身份碰撞风险。
- **整改：** 审计所有 shards/repair_tasks/bars 调用者，证明隔离边界；若扩展多市场，键与索引纳入完整身份及必要口径。迁移前只读统计、备份及恢复演练。
- **复现/验收：** 构造同名同周期同分片的 spot 和 futures 记录，独立状态不相互污染；旧库迁移重复执行结果一致。
- **当前状态：** OPEN；未运行、未修复、未提交。


### WS-01 — P0 · 静态确认

- **定位：** [`app/sources/binance_ws.py#L118-L175`](https://github.com/lilei0918/finpulse/blob/852d472/app/sources/binance_ws.py#L118-L175)
- **问题及影响：** 发送 SUBSCRIBE 后立即报告连接已订阅；接收循环跳过不含 data 的消息，因此该路径未处理订阅 ACK/拒绝响应。连接正常不能证明所有频道就绪。
- **整改：** 关联请求 id 和订阅集合，区分 socket_connected、subscription_pending、ready、rejected；ACK 超时及拒绝分批恢复，控制请求频率。
- **复现/验收：** Mock WS 返回 ACK 成功、拒绝、超时、部分批失败、普通行情；拒绝不得显示 ready，也不得导致无限重连。
- **当前状态：** OPEN；未运行、未修复、未提交。


### WS-02 — P1 · 静态确认

- **定位：** [`app/sources/binance_ws.py#L134-L175`](https://github.com/lilei0918/finpulse/blob/852d472/app/sources/binance_ws.py#L134-L175)；[`app/sources/binance_spot.py#L62-L73`](https://github.com/lilei0918/finpulse/blob/852d472/app/sources/binance_spot.py#L62-L73)
- **问题及影响：** 连接级静默和最后消息时间无法区分单个频道/标的异常。180秒静默阈值能缓解无成交误判但不解决单流冻结。
- **整改：** 连接、频道、标的、周期四级监控；行情稀疏时用订阅确认、心跳与按需低成本校验判定 idle/unknown，不能只凭无交易判死；断线后按最后已确认根补偿。
- **复现/验收：** 模拟 BTC 持续有消息、ETH K线流停止；连接仍正常但 ETH 可被发现；正常休市和冷门无成交不触发风暴。
- **当前状态：** OPEN；未运行、未修复、未提交。


### WS-03 — P0 · 静态确认

- **定位：** [`app/sources/binance_spot.py#L74-L119`](https://github.com/lilei0918/finpulse/blob/852d472/app/sources/binance_spot.py#L74-L119)
- **问题及影响：** REST 轮询和成交流都发实时 Tick，但 REST 该响应未携带明确事件时间；轮询异常捕获在整个标的循环之外，单标的错误会中止本轮剩余项。是否实际旧值覆盖需追踪 merge。
- **整改：** 区分 event_ts、received_ts、观察时间与 source；无事件时间的 REST 快照不得无条件覆盖近期 WS；单标的失败隔离，418/429全局冷却优先；必要时使用原生批量报价接口。
- **复现/验收：** 模拟慢 REST 晚于新 WS、某个 symbol 请求失败、全局封禁；价格不回退，其他标的在允许请求时继续更新。
- **当前状态：** OPEN；未运行、未修复、未提交。


### API-01 — P1 · 静态确认

- **定位：** [`app/market_data/ccxt_adapter.py#L59-L111`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/ccxt_adapter.py#L59-L111)
- **问题及影响：** 同步 CCXT 在线程中调用，外层 wait_for 超时不保证底层线程停止；信号量在协程退出后释放。共享 exchange 实例及全局限频预算是否安全需验证；当前已存在封禁检查及反馈。
- **整改：** 优先评估 async_support 或每实例有界队列；底层真实任务未退出前不释放其并发配额；请求开始前使用统一的作用域/权重预算，保持现有封禁联动；安全关闭客户端。
- **复现/验收：** 阻塞 Mock 请求直至外层超时，持续提交并观测实际活跃线程数不超上限；模拟429/418与重试，不发送冷却期内请求。
- **当前状态：** OPEN；未运行、未修复、未提交。


### SEC-01 — P0 · 静态确认

- **定位：** [`app/main.py#L1033-L1137`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py#L1033-L1137)
- **问题及影响：** 默认宽松 Origin 策略允许 GET/WS 等不经严格判断；严格模式仍允许空/null/file Origin，白名单比较主机而不比较完整 Origin。属于防护缺口，不等价于已证实可利用漏洞。
- **整改：** 默认严格 Host 与完整 scheme/host/port Origin 白名单；浏览器敏感 API/WS 强制会话认证；无 Origin CLI 走独立凭据；null/file 不作为自动信任凭证。兼容 Electron 同源本地路径并保留最小探活。
- **复现/验收：** ASGI/WS 测试可信同源、外部、同主机异端口、null、缺失、错误 Host 和合法 CLI；敏感查询不泄露，正式网写操作独立守卫继续生效。
- **当前状态：** OPEN；未运行、未修复、未提交。


### BUILD-01 — P1 · 静态确认

- **定位：** [`pyproject.toml#L4-L30`](https://github.com/lilei0918/finpulse/blob/852d472/pyproject.toml#L4-L30)；[`AGENTS.md#L137-L145`](https://github.com/lilei0918/finpulse/blob/852d472/AGENTS.md#L137-L145)
- **问题及影响：** 依赖条件明确仅 Python>=3.13 安装 Cryptofeed，项目运行规则记载3.12环境。环境差异是现状，不是依赖必然失效的证据。
- **整改：** 启动状态展示实际 Python、启用的 provider、回退原因、锁文件版本和 capabilities；明确3.12/3.13支持矩阵及 Windows/NixOS 打包条件。
- **复现/验收：** 分别构建两种 Python 环境；未装 Cryptofeed 时正确回退且不谎报运行引擎；实际 Windows 安装包验证另记。
- **当前状态：** OPEN；未运行、未修复、未提交。


### CI-01 — P1 · 静态确认

- **定位：** [指定提交](https://github.com/lilei0918/finpulse/commit/852d472)
- **问题及影响：** 基准提交修改现货 WS 静默阈值，提交信息包含 skip ci。仅凭提交信息不能断定 CI 未执行或测试失败。
- **整改：** 核心代码提交禁止跳过必须的检查；核对 GitHub Actions 实际触发/分支保护；失败不可通过删测试或改预期规避。
- **复现/验收：** 查提交对应 Actions/check runs；后续核心提交有可核实的后端、前端及安全测试结果。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-11 — P0 · 待验证

- **定位：** [`app/main.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py)；[`app/sources/futures_klines.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/sources/futures_klines.py)；[`app/kline_db.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_db.py)
- **问题及影响：** V1/V2 读取、补偿、缓存及实时写入是否共享同一完整性规则；修复成功是否经过复查并通知图表。
- **整改：** 绘制真实调用链和全部写入者；复用现有 repair queue；明确 detect→enqueue→fetch→validate→commit→revision event→recheck。保留旧接口，不另建V3。
- **复现/验收：** 注入头部/中间/尾部缺失、T+1延迟、404、坏归档、进程重启；队列持久、修复去重且前端无需手动刷新。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-12 — P1 · 待验证

- **定位：** [`app/kline_integrity.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_integrity.py)；[`app/main.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py)；[`app/kline_db.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_db.py)
- **问题及影响：** 完整率分母是否按用户请求和真实可用时段计算；空库、未知上市时间、未收盘、休市、数据源无权限是否误判。
- **整改：** 复用现有 analyzer，加入明确 requested_window/expected/observed/verified/unknown；无法计算期望数量时返回 null 与原因。
- **复现/验收：** 完全空库不能显示100%；周末休市、上市前、退市后、缺数据权限不产生虚假缺口；真实缺口可定位。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DQ-13 — P1 · 待验证

- **定位：** [`app/main.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py)；`app/sources/`；[`app/kline_db.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/kline_db.py)
- **问题及影响：** 归档和 REST 补偿的时间戳单位、分片覆盖、校验和、空文件/损坏文件、任务优先级、数据写入与任务完成事务一致性需验证。
- **整改：** 审查秒/毫秒/微秒转换，归档 404 分未发布/不可用；隔离坏文件；修复后从持久库重新验证才标记完成；退避抖动及公平调度。
- **复现/验收：** fixture 覆盖微秒数据、月初日包回退、重复分片、损坏ZIP、kill进程、磁盘满、数据库锁和重启恢复。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DER-01 — P1 · 待验证

- **定位：** [`app/market_data/ccxt_adapter.py#L163-L211`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/ccxt_adapter.py#L163-L211)；[`app/market_data/engine.py#L167-L198`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/engine.py#L167-L198)；[`app/market_data/model.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/market_data/model.py)
- **问题及影响：** OI 部分路径标记 amount_unit=contracts；需核对交易所原始字段与 CCXT 统一单位、contract_size 及线性/反向合约区别，不能据标签直接认定错误。
- **整改：** 以官方字段定义和固定真实样本核对 base_quantity、contracts、notional_value、value_currency；OI change 起止采样同口径，禁止跨币种或缺口插值。
- **复现/验收：** 固定 Binance/OKX 原始 payload，逐字段断言；缺 contract_size、缺样本、非原生周期、时间不齐、零分母时按能力状态返回。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DER-02 — P1 · 待验证

- **定位：** `app/market_data/`；`app/sources/`；`app/indicators/`；`web/src/indicators/`
- **问题及影响：** Funding、Basis、long/short ratio、Liquidations、CVD、Volume、Mark/Index 的单位、原始时间与 UI 展示是否一致。
- **整改：** 构建指标数据字典：原生周期、采样时间、分子分母、单位、来源、覆盖及质量；清算仅说明实际可观察推送；当前预测/结算资金费率区分；现货与期货同步计算基差。
- **复现/验收：** 用独立 reference fixture 验证每个指标；缺字段返回 null，真实零保留；禁止生成未经来源支持的历史点；Python/TS保持黄金样本一致。
- **当前状态：** OPEN；未运行、未修复、未提交。


### STOCK-01 — P1 · 待验证

- **定位：** `app/sources/`；[`app/main.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py)；`web/src/`
- **问题及影响：** Yahoo、腾讯及其他股票源的标的映射、复权、交易会话、延迟、停牌、早收盘、报价单位及不同来源回退需核对。
- **整改：** 使用交易所+symbol+session+adjustment身份；明示延时及最后有效时间；不将盘前/盘后/隔夜/合约当现货常规盘，不混合复权。
- **复现/验收：** NVDA拆股fixture、A股午休、港股节假日、美股夏令时和提前收盘；网络失败保留陈旧数据并标记，正常休市不报缺口。
- **当前状态：** OPEN；未运行、未修复、未提交。


### SEC-02 — P0 · 待验证

- **定位：** [`app/main.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py)；`app/trading/`；`Electron 主进程/preload（以仓库实际路径为准）`
- **问题及影响：** 真实账户所有路径是否强制只读，账户查询鉴权、凭据存储、日志、Electron IPC、启动参数及远程导航边界尚未完整审查。
- **整改：** 逐一列出真实账户端点及最终网络客户端；正式网下单、撤单、平仓、划转、杠杆必须在服务层和最终客户端拒绝，不能被配置绕过；OS密钥库/文件权限、短期会话token、脱敏、contextIsolation、IPC白名单；不得读取或外传真实凭据。
- **复现/验收：** Mock 正式网 transport，断言任何写调用网络请求数为0；测试网模拟下单允许；注入外部网页/恶意IPC/日志异常，敏感数据不出现。
- **当前状态：** OPEN；未运行、未修复、未提交。


### FE-01 — P0 · 待验证

- **定位：** `web/src/（ChartPanel、图表请求和 WS 相关实现，实际文件待定位）`
- **问题及影响：** 快速切换标的、周期、来源或图表实例时，旧响应是否覆盖新数据；历史修复是否使旧缓存失效。
- **整改：** 使用完整身份+chartId+generation，AbortController 或等价取消与提交前二次校验；历史 revision 单调应用，缺序列时完整重同步；增量更新保留现有A1设计。
- **复现/验收：** 延迟旧请求使其在新请求后完成，断言不覆盖；卸载图表后无状态写入；模拟历史修复及 WS 重连消息丢失。
- **当前状态：** OPEN；未运行、未修复、未提交。


### FE-02 — P1 · 待验证

- **定位：** [`web/src/App.tsx`](https://github.com/lilei0918/finpulse/blob/852d472/web/src/App.tsx)；`web/src/（store、hooks、组件）`
- **问题及影响：** 根级订阅、组件重渲染、定时器/WS监听生命周期、缓存边界和错误隔离需实际 profile。
- **整改：** 保留结构共享、行级订阅、虚拟滚动、memo及 series.update；按域拆分 Store，控制缓存预算；用局部错误边界和诊断替代整页崩溃。
- **复现/验收：** 回放300/800标的，四图、交易页和持续切换；记录FPS、CPU、内存、render次数、监听数，比较同一基准环境。
- **当前状态：** OPEN；未运行、未修复、未提交。


### ARCH-01 — P1 · 待验证

- **定位：** [`app/main.py`](https://github.com/lilei0918/finpulse/blob/852d472/app/main.py)；`app/market_data/`；`app/sources/`；[`web/src/App.tsx`](https://github.com/lilei0918/finpulse/blob/852d472/web/src/App.tsx)
- **问题及影响：** 入口文件职责集中，迁移风险和重复路径需以调用图和测试确定；禁止以文件行数推断缺陷。
- **整改：** 按业务域逐模块提取 Router/Service/Lifecycle，保持依赖单向、API契约与持久化兼容；统一行情入口与身份，旧路径通过兼容层逐步退役。
- **复现/验收：** 每次只迁移一个模块，比较 OpenAPI、响应 fixture、启动关闭、异常码及性能；旧路径移除前验证无调用者。
- **当前状态：** OPEN；未运行、未修复、未提交。


### OBS-01 — P1 · 待验证

- **定位：** `现有 health/诊断接口与前端设置页面（先定位）`
- **问题及影响：** 现有健康页是否覆盖全链路、修复任务、数据缺口与真实引擎，尚未验证。
- **整改：** 扩展现有诊断中心，不重复建采集器；分页展示标的×周期、expected/actual、age、source、revision、queue、限频、DB状态；人工修复有确认、限频和审计；读取仅使用缓存/摘要。
- **复现/验收：** 人为注入缺口、陈旧行情、封禁、休市、部分数据，UI分别显示；批量列表不产生全量上游请求，不阻塞正常行情。
- **当前状态：** OPEN；未运行、未修复、未提交。


### BUILD-02 — P2 · 待验证

- **定位：** [`pyproject.toml`](https://github.com/lilei0918/finpulse/blob/852d472/pyproject.toml)；`锁文件`；`打包脚本`；`Nix 配置`；`.github/workflows/`
- **问题及影响：** 依赖可复现性、漏洞、许可证、运行时文件路径、打包迁移及跨平台差异尚未完整检查。
- **整改：** 使用实际锁文件与构建矩阵；输出 SBOM 和依赖扫描（注明数据库时间）；Windows/NixOS 用最小权限；无凭据样例及干净安装升级测试。
- **复现/验收：** 固定依赖重建，两平台启动、存储路径、升级保留历史，功能回退可见；无法实测平台标未验证。
- **当前状态：** OPEN；未运行、未修复、未提交。


### DOC-01 — P2 · 待验证

- **定位：** [`AGENTS.md`](https://github.com/lilei0918/finpulse/blob/852d472/AGENTS.md)；[`docs/INDICATOR_PROGRESS.md`](https://github.com/lilei0918/finpulse/blob/852d472/docs/INDICATOR_PROGRESS.md)；[`README.md`](https://github.com/lilei0918/finpulse/blob/852d472/README.md)；`实际设计/审计文档`
- **问题及影响：** 文档中历史完成状态不等价于本提交的实际实现。需检查配置默认值、运行模式、命令和接口是否一致。
- **整改：** 维护现有进度文档及本报告/追踪表；陈旧内容明确历史版本；按代码验证运行模式、参数与正式网限制；避免删除有价值的历史决策。
- **复现/验收：** 逐条对照配置/代码/测试；每项已完成有提交及测试证据，未知状态明确标注。
- **当前状态：** OPEN；未运行、未修复、未提交。


### TEST-01 — P1 · 待验证

- **定位：** `tests/`；`web/scripts/`；`.github/workflows/`
- **问题及影响：** 基准测试、故障注入、全周期与长稳覆盖目前未实跑，不能声称测试通过。
- **整改：** 先记录当前基线及已失败项，再加每个缺陷的红灯回归；固定随机种子、时钟、临时SQLite和Mock网络；建立72h长稳和恢复演练。
- **复现/验收：** 按 AGENTS.md 执行全量命令；输出通过/失败/跳过、耗时、环境和fixture；72h未完成则标未验证，不以短跑冒充。
- **当前状态：** OPEN；未运行、未修复、未提交。


## 4. 统一 K 线服务实施约束

### 4.1 权威身份、时间和质量契约

- 唯一序列身份：exchange、market_type、native_instrument_id、settlement/quote（必要时）、price_type、timeframe、session、adjustment。优先复用现有 Instrument 与能力矩阵；不要机械新增重复模型。所有缓存键、WS 订阅键、修复键与持久化键须遵循同一规则。
- 原始时间统一 UTC 毫秒；明确 exchange_event_ts（可空）、received_ts、open_ts、close_ts 与 observed_at。单调时间用于超时，不用于市场事件排序。日历周期用原生锚点，股票用交易所会话日历。
- `closed` 与 `quality` 独立。建议复用现有状态枚举，至少能表达 complete/ok、partial/insufficient、stale、backfilling、unsupported、unavailable/error；实际名称以现有契约为准。正常休市/无成交通过 session/availability 表示，不冒充数据异常。
- 元数据至少包括 requested_window、coverage_start/end、expected_count（未知时null）、observed_count、valid_closed_count、missing_count（未知时null）、source/provenance、last_verified_at、revision、reason。不能用返回根数代替覆盖率；不支持时不伪造计数。
- 完整率 = 请求范围内已验证有效的已收盘时间戳数量 / 请求范围内应有的已收盘时间戳数量；分母未知或无应有根时用明确状态，不强行记100%。预期范围要扣除上市前、退市后、非交易会话及已知源能力限制。

### 4.2 写入与修复闭环

原生采集/归档 → 适配及身份标准化 → 校验与合并 → 唯一权威历史存储 → 窗口读取/完整性检测 → 已有修复队列 → 原生补偿 → 重新验证并提交 → 历史 revision 通知消费者。

同一序列的读者和写入者必须列出清单。WS 未收盘更新仅用于临时状态；已收盘修正保留审计痕迹。批量 staging/flush 不得被重构为逐 tick 同步 SQLite。修复成功必须以实际持久化内容复核为准，不能以 HTTP 200 或队列任务退出为准。异步通知通过现有 WS 扩展或轻量 revision 查询；不为每个图表新增连接。补齐期间保持已有有效历史可见，并显示真实数据状态。

### 4.3 调度与容量

前台活跃图表、持仓标的、用户指定收藏可获得较高优先级；其余后台任务有公平调度与可配置上限。请求按完整序列身份及范围去重；合并重叠区间时不得丢失更大的历史需求。所有缓存、任务映射、线程池、WS订阅有容量边界及退出清理。限频预算统一记录 scope、weight、冷却状态、请求失败原因；HTTP 418/429 遵守 Retry-After 或封禁截止时间，禁止通过替换客户端规避限制。

## 5. 必测矩阵

| 维度 | 覆盖要求 |
|---|---|
| 市场 | Binance spot/USD-M、OKX swap（按实际能力）、Binance TradFi、Yahoo美股、腾讯A/H股及实际启用其他来源 |
| 周期 | 1m、3m、5m、15m、30m、1h、2h、4h、6h、8h、12h、1d、3d、1w、1M、1y；能力矩阵不支持的周期必须显示 unsupported，而非伪造 |
| 窗口 | 空、单根、部分、完整、头缺、中缺、尾缺、重复、乱序、坏OHLC、非有限值、未收盘 |
| 时间 | 月末、闰年、跨年、周线锚点、DST、休市、提前收盘、停牌、上市/退市 |
| 回源 | 404/T+1、429/418、503、超时、坏归档、半截响应、分页重叠、空响应 |
| WS | 订阅ACK拒绝、静默连接、单流静默、乱序、重复、重连、订阅更换 |
| 持久化 | staging/flush 并发、事务回滚、数据库锁、磁盘满、进程中断、重启、迁移、修复任务去重 |
| UI | 四图并行、同名跨市场、快速切换、修复推送、休市/过期/不足状态、工作区恢复 |
| 安全 | Host/Origin/token/WS/IPC、凭据脱敏、正式网全部写操作拒绝、模拟或测试网正常 |
| 性能 | 300及800标的回放（不等于同时向外部发请求）、1/4图、24–72h长稳、内存及任务数增长 |

优先使用固定 payload、冻结时钟、临时数据库及受控 Mock，不依赖实际行情时刻使测试随机失败。真实交易所只做获授权的只读校验，并限制请求。股票与不同交易所不强求完全相同周期支持。

## 6. 验收门槛与执行命令

目标值均为建议，不是实测结果。P0 关闭要求回归测试红→绿，且相关集成测试无新增失败；没有运行权限时不得关闭。P1/P2 使用相同证据标准。记录基准与整改版本的相同测试环境、数据量、硬件及网络条件。

| 指标 | 建议验收 |
|---|---|
| 可取得范围的已收盘 K 线最终完整率 | 100%；不可取得范围明确标注 |
| 未标记跨市场污染/重复时间戳/收盘状态错误 | 0 |
| 正式网写请求 | 0（Mock transport 断言） |
| 本地热缓存 K 线接口 P95 | 目标 ≤200ms，明确窗口与并发 |
| 本地行情处理 P95 | 目标 ≤100ms，不含外部网络延迟 |
| WS 恢复 | 健康网络和未限频条件下目标 ≤10秒；受交易所限制时以合规恢复为准 |
| 稳定性 | 72h 无崩溃、无不受控资源增长；未跑足不得宣称通过 |
| 核心行情与安全分支覆盖 | 目标≥90%，但不能替代关键场景断言 |

按照 AGENTS.md 的原有检查顺序，确认本地实际工作目录、依赖与脚本后运行（以下 shell 形式按仓库根目录执行）：

```bash
git status --short
git log --oneline -5
git rev-parse HEAD
.venv/bin/python -m pytest -q
(cd web && ./node_modules/.bin/tsc --noEmit)
(cd web && ./node_modules/.bin/tsc -p tsconfig.indicator-tests.json)
node --test web/scripts/indicator-tests.cjs
(cd web && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build)
```

依赖安装、网络权限、脚本路径若与实际版本不同，使用仓库的锁定依赖和等价命令，记录差异。禁止跳过核心代码检查，不得为通过测试而修改正确的期望或删除断言。历史指标公式修改遵循文档→双语言实现→版本及 fixture 更新。

## 7. 实施顺序（不是要求一次性大重构）

1. 建立基线、读取进度、核查完整调用链、检查本报告每项证据；更新跟踪表，先做最小回归测试。
2. P0：优先解决窗口、收盘状态、身份、周期边界、聚合和写入仲裁，再处理 WS ACK、REST/WS竞态和安全边界；同步核查前端竞态与正式网守卫。每个独立修复测试→文档→提交，不覆盖用户修改。
3. P1：统一读取和修复闭环；加强 shadow、限频、归档、衍生品、股票会话与诊断；根据验证结果渐进拆分架构。先证明数据可靠，后扩展 UI。
4. P2：依赖/平台/文档维护；执行全量回归及压力、长稳、安装升级测试；交付真实结果，不把目标值当测量值。

## 8. 最终交付报告模板（由执行 Agent 填写）

- baseline SHA / final SHA / 实际修改文件：未产生
- 静态确认数 / 本地复现数 / 误报或已修复项：待执行 Agent 复核
- 修复数 / 未解决数 / 阻塞项：本次修复0，所有任务仍OPEN
- 每项 Git SHA、红灯测试、绿灯测试、日志路径：未产生
- 后端测试、TS 类型检查、指标 fixture、前端构建、E2E：未运行
- 数据完整率、历史修正到达前端延迟、P50/P95/P99、CPU、RSS、队列深度：基准及整改后均未测量
- 安全结论：仅确认静态边界问题；未证明可利用漏洞，未完成正式网守卫全链路测试，不得据此宣布安全验收通过
- Windows/NixOS 运行情况与72h长稳：未验证
- 数据迁移/回滚计划、剩余风险、后续维护责任：待填

## 9. 给执行 AI 的指令

将本报告及 `REMEDIATION_TRACKER.md` 放入项目 docs/，按仓库 AGENTS.md 执行。先用最新实际源码逐项验证，不要盲目照抄整改建议或为满足报告而重复已存在的功能。需要修改时先写复现测试，确认失败原因后以最小变更修复，并跑相关及全量测试。记录每次实际提交和证据，独立可回滚；未经验证不关闭条目。可独立执行的任务持续执行，环境/凭据/真实资金/不可逆迁移受阻时记录原因并继续其他安全任务。禁止伪造行情、测试结果、提交、性能数据与完成度。
