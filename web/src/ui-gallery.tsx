/**
 * UI Kit 第二入口。只在显式打开 /ui.html 时加载；主应用不会 import 本文件。
 * 用于组件审查、键盘/焦点/disabled 回归和主题截图。
 */
import { StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";
import { Activity, Bell, RefreshCcw } from "lucide-react";
// Gallery uses the production typography/shape foundation so component density
// (font stack, 10/11/12px tokens, 22/26/29px control heights) is identical.
// It does not import gallery code from the production entry, but it must import
// the same baseline CSS to be a truthful preview.
import "./styles.css";
import "./ui/ui.css";
import { Button, IconButton } from "./ui/Button";
import { Field, Input, Popover, SwitchRow } from "./ui/Controls";
import { Dialog } from "./ui/Dialog";
import { ErrorState, Kbd, Skeleton } from "./ui/Feedback";
import { ChangePercent, DataFreshness, MarketStatus, MetricCard, Price, SourceStatus, Volume } from "./ui/Finance";
import { Menu } from "./ui/Menu";
import { PanelHeader, Toolbar, ToolbarSeparator, ToolbarSpacer } from "./ui/Panel";
import { Select } from "./ui/Select";
import { Segmented, TabPanel, Tabs } from "./ui/Tabs";
import { toast, UiProvider } from "./ui/Toast";
import { Tooltip } from "./ui/Tooltip";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="gallery-section">
      <h2>{title}</h2>
      <div className="gallery-row">{children}</div>
    </section>
  );
}

function Gallery() {
  const [theme, setTheme] = useState<"dark" | "light">(
    document.documentElement.dataset.theme === "light" ? "light" : "dark",
  );
  const [tab, setTab] = useState("overview");
  const [seg, setSeg] = useState("1h");
  const [select, setSelect] = useState("okx");
  const [checked, setChecked] = useState(true);
  const [dialog, setDialog] = useState(false);
  const [value, setValue] = useState("100");

  const switchTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("finpulse_theme_v2", next); } catch (e) {}
    setTheme(next);
  };

  return (
    <main className="gallery">
      <header className="gallery-head">
        <div><b>FINPULSE UI KIT</b><span>第二入口 · 不进入生产主包</span></div>
        <div>
          <Button onClick={switchTheme} icon={<Activity size={13} />}>{theme === "dark" ? "浅色" : "深色"}</Button>
          <Button variant="primary" onClick={() => toast({ title: "已保存", description: "Toast 走 Portal", type: "success" })}>
            发通知
          </Button>
        </div>
      </header>

      <Section title="Button / IconButton / Tooltip">
        <Button>默认</Button>
        <Button variant="primary">主操作</Button>
        <Button variant="danger">危险</Button>
        <Button disabled>禁用</Button>
        <Tooltip content="刷新行情" shortcut="R"><IconButton label="刷新"><RefreshCcw size={13} /></IconButton></Tooltip>
        <IconButton label="提醒" active><Bell size={13} /></IconButton>
      </Section>

      <Section title="Toolbar / Menu / Select">
        <Toolbar aria-label="示例工具栏">
          <Button size="xs">监控</Button><Button size="xs" active>分析</Button>
          <ToolbarSeparator /><ToolbarSpacer />
          <Select value={select} onValueChange={setSelect} aria-label="交易所" options={[
            { value: "okx", label: "OKX" }, { value: "binance", label: "Binance" },
          ]} />
          <Menu trigger={<Button>菜单</Button>} entries={[
            { id: "refresh", label: "刷新", onSelect: () => toast({ title: "刷新" }) },
            { id: "disabled", label: "禁用项", disabled: true, onSelect: () => {} },
          ]} />
        </Toolbar>
        <Popover trigger={<Button>Popover</Button>} title="浮层"><p>内容与触发器分离，Portal 渲染。</p></Popover>
      </Section>

      <Section title="Input / Switch / Field">
        <Field label="委托数量"><Input numeric value={value} onChange={(e) => setValue(e.target.value)} /></Field>
        <Field label="错误示例" error="超出可用保证金"><Input numeric invalid defaultValue="999999" /></Field>
        <SwitchRow label="声音提示" hint="仅提醒" checked={checked} onCheckedChange={setChecked} />
      </Section>

      <Section title="Tabs / Segmented">
        <Tabs value={tab} onValueChange={setTab} aria-label="示例选项卡" items={[
          { value: "overview", label: "概览" }, { value: "orders", label: "委托" },
        ]}>
          <TabPanel value="overview">当前面板内容</TabPanel>
        </Tabs>
        <Segmented value={seg} onValueChange={setSeg} aria-label="示例分段" items={["1m", "15m", "1h", "4h"].map((v) => ({ value: v, label: v }))} />
      </Section>

      <Section title="Finance">
        <Price value={47350.25} direction="up" size="lg" />
        <ChangePercent value={1.24} />
        <ChangePercent value={null} />
        <Volume value={123456789} />
        <MarketStatus market="crypto" session="24x7" />
        <SourceStatus name="binance" connected />
        <DataFreshness level="live" ageMs={1200} source="ws" />
      </Section>

      <Section title="MetricCard / Feedback">
        <MetricCard label="账户权益" value="4,813.81" delta={1.2} hint="USDT" />
        <MetricCard label="可用保证金" value={null} hint="不可用" />
        <Skeleton width={120} />
        <div><Kbd>⌘</Kbd><Kbd>K</Kbd></div>
        <ErrorState title="读取失败" hint="请重试" detail="HTTP 502" compact onRetry={() => toast({ title: "重试" })} />
      </Section>

      <Section title="Dialog">
        <Button onClick={() => setDialog(true)}>打开 Dialog</Button>
        <Dialog open={dialog} onOpenChange={setDialog} title="确认" description="这是可关闭的对话框" footer={
          <><Button onClick={() => setDialog(false)}>取消</Button><Button variant="primary" onClick={() => setDialog(false)}>确认</Button></>
        }>
          <p>Dialog 使用 focus trap 与 Escape 关闭。</p>
        </Dialog>
      </Section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode><UiProvider><Gallery /></UiProvider></StrictMode>,
);
