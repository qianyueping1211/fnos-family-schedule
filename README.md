# 家庭排班排课（fnOS 原生 FPK 应用）

面向飞牛 fnOS 的原生轻量 Web 应用（**无 Docker、无需登录、纯 Python 3 标准库 + SQLite 本地持久化**），用于同屏查看**妈妈轮班排班**与**孩子语数英排课**。

## 核心功能

1. **妈妈轮班排班**
   - 内置 6 天默认循环：`白班 → 白班 → 大夜 → 小夜 → 休息 → 休息`（默认基准日 `2027-01-03` 为第 1 天白班）。
   - 支持自由修改轮班顺序、周期天数与起始基准日。
   - 支持任意单日点击临时调班，并可一键恢复为周期默认。
   - 内置离线农历、二十四节气与法定节假日（`假`）角标，局域网离线可用。

2. **孩子排课（语文 / 数学 / 英语，可扩展）**
   - 默认单节课时 **150 分钟（2.5 小时）**，课间最小空档 **30 分钟**（均可在设置中调整）。
   - **每周固定课表** + **按天灵活排课 / 临时调课 / 单次取消** 双模式支持。
   - **严格防冲突校验**：新增、编辑或调课时自动拦截时间重叠及课间空档不足 30 分钟的安排。
   - **智能空闲时段推荐**：自动避开已有课程及前后 30 分钟缓冲，一键点击推荐时段快速排课。
   - 月历视图与周历时间轴视图同屏展示班次与课程，方便日常对照。

3. **数据持久与平滑升级**
   - SQLite 数据库保存在飞牛 `${TRIM_PKGVAR}/schedule.db`，FPK 升级时自动保留数据并在 `cmd/upgrade_init` 备份一份 `schedule.db.pre-upgrade.bak`。
   - 支持界面内一键导出/导入 JSON 备份。

## 本地运行与测试

```bash
# 运行自动化测试门禁
python3 -m unittest discover -s tests -v

# 本地启动服务（默认端口 18320）
python3 app/server/app.py --port 18320 --db ./local_schedule.db
```

启动后浏览器直接访问 `http://127.0.0.1:18320`（无需登录）。

## GitHub 自动构建签名 FPK 与升级发版

本仓库已内置遵循飞牛开发者证书规范的 `.github/workflows/release.yml`：

1. 在 GitHub 仓库 `Settings -> Secrets and variables -> Actions` 添加两个 Repository Secrets：
   - `FNPACK_SIGNING_KEY`（开发者私钥 PEM，首行为 `-----BEGIN PRIVATE KEY-----`）
   - `FNPACK_SIGNING_CERT`（飞牛开发者中心签发的证书 PEM，首行为 `-----BEGIN CERTIFICATE-----`）
2. 推送到 `custom/main` 分支：
   - 每次需要发版时，先跑 `bash custom/run_tests.sh` 通过门禁，再将 `custom/REVISION` 整数 `+1` 并提交推送。
   - GitHub Actions 会自动校验签名凭据、跑测试门禁、按 `主.次.(补丁×1000+修订号)` 递增 `manifest` 版本号、用 `fnpack` 构建签名 `.fpk`、核验 `META-INF` 与 `cmd/main` 权限，并自动创建测试版 Release。
   - 在飞牛应用中心手动安装或升级 `.fpk` 验证通过后，可将 Release 提升为正式版。
