# Ego 浏览器与 Google Flow 操作规范

本文件规定 AI 如何通过 `ego-browser` 稳定、安全地操作 Google Flow（`https://flow.google.com/`），完成 720p 分段独立生成与官方 1080p 高清重塑。

---

## 1. 操作前必守纪律

1. **先读当前版本接口**：每轮浏览器操作前，先确认运行过 `ego-browser skill`，严格按其列出的 API（`listTaskSpaces`、`claimTaskSpace`、`takeOverTaskSpace`、`taskSpace`、`page.snapshot()`、`page.click()`、`page.fill()`、`page.setInputFiles()`、`page.waitForFileChooser()`、`task.handOff()`、`task.finish()`）编写 `ego-browser nodejs` 脚本，不猜测不存在的 Playwright 方法。
2. **优先复用已有窗口与标签**：
   - 先调用 `listTaskSpaces()` 查找已有窗口（若本机 `~/.config/flow-talking-head/config.json` 指定了 `ego.profile_id` 或 `ego.profile_name`，优先匹配该配置；否则优先复用已打开 `flow.google.com` 的空间或当前用户空间）。
   - 严禁每次对话反复新建重复窗口。
3. **绝对路径与无环境变量原则**：`ego-browser nodejs` 进程不继承当前 shell 的工作目录和环境变量，所有上传/下载路径必须直接写死为**绝对路径**。
4. **模型硬红线**：
   - 视频模型默认选用 **Omni 1.2 Flash**，Agent 模式选 **Standard（标准）**，画幅 **16:9**，首轮生成 **720p**。
   - **严禁选用 `veo_3_1_lite` / `veo-lite` / `veo-lite-lp`**。若页面找不到 Omni 1.2 Flash，立即停下向用户说明当前可见模型，等待确认。
5. **登录、验证码与付费门禁**：
   - 遇到未登录、账号切换、或人机验证（CAPTCHA），立即调用 `await task.handOff()`，请用户在 Ego 窗口亲自完成后再接回控制权，绝不索取密码或尝试绕过验证。
   - 点击正式生成（720p）或高清重塑（1080p）前，**必须从页面快照核实当前账号、模型、条数、预计积分消耗并向用户确认**。
6. **收尾必留页面、绝不关窗**：每轮浏览器工作结束后，在单独脚本中调用 `await task.finish({ keep: [page.label] })`，把 Flow 页面完好留给用户查看。

---

## 2. 接入 Ego 浏览器并核验 Flow 状态

根据本机配置（若有 `profile_id` / `profile_name` 则传入匹配条件，否则自动查找已有 `flow.google.com` 或现成空间）：

```bash
ego-browser nodejs <<'EOF'
const PROFILE_ID = null;   // 若 ~/.config/flow-talking-head/config.json 指定了 ego.profile_id 则填入，否则留 null
const PROFILE_NAME = null; // 若指定了 ego.profile_name 则填入，否则留 null

const spaces = await listTaskSpaces();
let existing = null;
if (PROFILE_ID || PROFILE_NAME) {
  existing = spaces.find(
    (s) => (PROFILE_ID && s.profileId === PROFILE_ID) || (PROFILE_NAME && s.profileName === PROFILE_NAME)
  );
}
if (!existing) {
  existing = spaces.find((s) => (s.title || "").toLowerCase().includes("flow")) || spaces[0];
}

const task = !existing
  ? await taskSpace("Google Flow", PROFILE_ID ? { profileId: PROFILE_ID } : {})
  : existing.ownership === "user"
    ? await claimTaskSpace(existing.id)
    : existing.ownership === "agentDelegatedToUser"
      ? await takeOverTaskSpace(existing.id)
      : await taskSpace(existing.id);

const tabs = await task.tabs();
const managed = await task.pages();
let page = managed.find((p) => true);
if (!page) {
  const flowTab =
    tabs.find((t) => (t.url || "").includes("flow.google.com")) ||
    tabs.find((t) => t.active) ||
    tabs[0];
  page = flowTab ? await task.adopt(flowTab.page) : await task.newPage();
}

if (!(await page.url()).includes("flow.google.com")) {
  await page.goto("https://flow.google.com/", {
    waitUntil: "domcontentloaded",
    timeout: 30000,
  });
}

console.log({ spaceId: task.spaceId, page: page.label, url: await page.url() });
console.log(await page.snapshot());
EOF
```

核验快照中的 4 项信息并向用户确认：
1. **登录状态与 Google 账号**（未登录 → `await task.handOff()` 请用户登录）
2. **可用积分 / 套餐状态**
3. **项目位置**（新建项目或复用指定项目）
4. **Agent 模式（Standard / 标准）与默认视频模型（Omni 1.2 Flash）**

---

## 3. 提交 720p 独立首帧口播生成（分批隔离对话）

1. **控制单对话批次规模（≤ 5 段/对话）**：
   - 全片 ≤ 5 段时，在目标项目内发起 1 个干净新对话，使用 `<WORK_DIR>/flow_prompt.txt`；
   - 全片 > 5 段时，按 `flow.py prompt` 自动生成的 `flow_prompt_batch1.txt`、`flow_prompt_batch2.txt`... **每批在同项目新开一个干净对话**，每批均重新附上同一张 `<WORK_DIR>/photo.png`，避免超长对话历史干扰模型；
   - 后续若需局部补拍，同样在同项目**新开干净对话 + 重新附上同一张原图**，并用 `flow.py prompt <WORK_DIR> --shots <段号...>` 生成补拍指令。
2. **上传唯一高清底图**：通过输入框附件按钮（`add` / 上传媒体）配合 `page.waitForFileChooser()`、`page.setInputFiles()` 或选择项目媒体库中同一张原图，附加 `<WORK_DIR>/photo.png`（本地上传必须用绝对路径）。核实快照中该原图已成功附加。
3. **确认模式为 Standard（标准）**：若页面处于 Deep Thinking / 深度思考或其他非标准模式，切换为 **Standard（标准）**。
4. **填入当前批次指令**：填入本批拍摄指令（每段各自独立、使用所附同一张原图为唯一首帧、尾帧自由、Omni 1.2 Flash、16:9、720p、每段 1 条、动作说明无引号词）。
5. **逐批费用与参数门禁**：向用户列出当前账号、模型、批次数、段数、每段时长及预计积分；获确认后逐批提交生成，保存各批提交回执快照（如 `Summary · N 个视频 · XXX cr`）到 `<WORK_DIR>/flow_receipt_batch*.txt`。
6. **等待完成、记录映射与下载**：
   - 使用适度间隔轮询 `page.snapshot()`（建议 10–15 秒一次，严禁高频死循环）观察所有视频状态变为可播放/可下载。
   - 若请求超时或中断，先在当前项目聊天记录与素材库里核查已有任务，绝不盲目重复提交导致双倍扣费。
   - 逐条下载全部 720p 原片到 `<WORK_DIR>/raw/`（补拍放独立目录如 `raw_reshoot1/`），并把每条视频对应的 **对话 URL、卡片序号/素材标识与下载文件名** 记入 `<WORK_DIR>/flow_cards.json`（便于后续跨批精准定位官方 1080p 重塑）。下载后用 `ffprobe` 核实每条均为 `1280x720`、完整可解码且带音频轨。

---

## 4. 执行 Flow 官方 1080p 高清重塑（预览确认后才做）

只有在 720p `preview` 经用户确认口型、手势、画面零杂字和接缝满意（且所有高残差/未评估告警已处理或显式确认）后，才执行本步：

1. 对照已认领段号与 `<WORK_DIR>/flow_cards.json` 的对话 URL / 卡片映射，回到各段实际生成的 Flow 对话（含分批与补拍对话）逐条定位确认通过的 720p 原片，绝不凭位置盲猜。
2. 在视频右键/操作菜单的下载子菜单中找到官方 **1080p 高清重塑 / Upscale (1080p)** 入口，逐条读取页面显示的积分报价。
3. **向用户报清本次高清重塑总条数与总积分消耗并获确认**（若用户已明确授权小额必要点数免逐次确认，按当次授权执行并事后如实报账）。
4. 逐条发起 1080p 重塑，等待全部完成并下载到 `<WORK_DIR>/raw_hd/`；核对每条清晰度为 `1920x1080`、帧数与对应 `0i.mp4` 完全一致后，按对应段号保存副本为 `<WORK_DIR>/01-hd.mp4` .. `<WORK_DIR>/0N-hd.mp4`。
5. 随后运行 `flow.py render <WORK_DIR> --hd --preview <WORK_DIR>/preview --out <WORK_DIR>/final`，由脚本自动完成逐帧 `shift-MAE` 防错位校验并输出最终 1080p 成片。

---

## 5. 收尾归还窗口控制权

每轮浏览器操作结束，单独执行：

```bash
ego-browser nodejs <<'EOF'
const task = await taskSpace(<SPACE_ID>);
await task.finish({ keep: ["<PAGE_LABEL>"] });
EOF
```

绝不要传 `keep: []` 关闭用户的 Flow 页面。
