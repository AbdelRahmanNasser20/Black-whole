import * as React from "react";

interface Props {
  children: React.ReactNode;
  /** Short label for the failed area, e.g. "map" — shown in the fallback. */
  label?: string;
}

interface State {
  error: Error | null;
}

/**
 * Minimal error boundary so a runtime error (Leaflet, geo data, etc.) surfaces
 * as an inline message instead of white-screening the whole app.
 */
export class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error(`[ErrorBoundary${this.props.label ? `:${this.props.label}` : ""}]`, error, info);
  }

  render() {
    if (this.state.error) {
      return (
        <div className="flex h-full w-full flex-col items-center justify-center gap-2 p-6 text-center">
          <div className="text-2xl">⚠️</div>
          <div className="font-semibold">
            The {this.props.label ?? "view"} hit an error.
          </div>
          <div className="max-w-md break-words text-xs text-muted-foreground">
            {this.state.error.message}
          </div>
          <button
            onClick={() => this.setState({ error: null })}
            className="mt-2 rounded-md border px-3 py-1.5 text-sm hover:bg-accent"
          >
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
