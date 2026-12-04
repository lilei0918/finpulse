import { Flag } from "lucide-react";
import { FLAG_COLORS, cycleFlag, flagColor, setFlag, useFlags } from "../flags";

/** 自选行/卡片上的 5 色旗标按钮；点击循环颜色，右键清除。 */
export function FlagButton({ itemKey }: { itemKey: string }) {
  const flags = useFlags();
  const flag = flags[itemKey];
  const info = FLAG_COLORS.find((item) => item.id === flag);
  return (
    <button
      type="button"
      className={`flag-btn ${flag ? "on" : ""}`}
      style={flag ? { color: flagColor(flag), borderColor: flagColor(flag) } : undefined}
      title={info ? `${info.label}色旗标（点击切换，右键清除）` : "添加旗标（点击循环颜色）"}
      aria-label={info ? `旗标：${info.label}` : "添加旗标"}
      onClick={(event) => {
        event.stopPropagation();
        cycleFlag(itemKey);
      }}
      onContextMenu={(event) => {
        event.preventDefault();
        event.stopPropagation();
        if (flag) setFlag(itemKey, null);
      }}
    >
      <Flag size={11} fill={flag ? "currentColor" : "none"} />
    </button>
  );
}
