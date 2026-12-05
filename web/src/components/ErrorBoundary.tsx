import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
  /** 出错时的降级范围说明，例如「图表面板」。 */
  scope?: string;
  /** 局部边界用紧凑样式，整页边界用完整样式。 */
  compact?: boolean;
}

interface State {
  error: Error | null;
}

/**
 * 渲染异常兜底。
 *
 * 这是一个常开窗口：任何未捕获的渲染错误都会让整页白屏，且用户拿不到任何信息。
 * 整页包一层，图表面板再各包一层，避免一张图崩掉拖垮整个终端。
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // 保留到控制台，方便用户在 Electron devtools 里复制
    console.error(`[FINPULSE] ${this.props.scope || "页面"}渲染失败`, error, info.componentStack);
  }

  private retry = (): void => {
    this.setState({ error: null });
  };

  private reload = (): void => {
    window.location.reload();
  };

  render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;

    const detail = `${error.name}: ${error.message}`;
    if (this.props.compact) {
      return (
        <div className="error-boundary compact" role="alert">
          <b>{this.props.scope || "面板"}渲染失败</b>
          <span className="error-detail" title={detail}>{detail}</span>
          <button className="mini" onClick={this.retry}>重试</button>
        </div>
      );
    }
    return (
      <div className="error-boundary" role="alert">
        <b>界面渲染失败</b>
        <span className="error-detail" title={detail}>{detail}</span>
        <span className="error-hint">
          行情与提醒仍在后端运行；重新加载即可恢复。若反复出现，请把下面的信息反馈出来。
        </span>
        <div className="error-actions">
          <button onClick={this.reload}>重新加载</button>
          <button onClick={this.retry}>仅重试渲染</button>
        </div>
      </div>
    );
  }
}
