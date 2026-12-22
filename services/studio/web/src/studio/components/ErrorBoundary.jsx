import { Component } from "react";
import StatusPage from "../../components/StatusPage";

/** Catches a page that fails while rendering, so one broken page shows a card with a way out instead of a blank Studio.
 *  It resets when `resetKey` changes (the next page the person opens). */
export default class ErrorBoundary extends Component {
  state = { error: null };

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidUpdate(previous) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState({ error: null });
  }

  componentDidCatch(error, info) {
    console.error("Studio page failed to render", error, info?.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <StatusPage
        kind="error"
        error={this.state.error}
        fill={false}
        title="This page hit a problem"
        lead="Something went wrong while showing it. Your data is safe."
        onRetry={() => this.setState({ error: null })}
        home={window.location.pathname.split("/").slice(0, 3).join("/") || "/"}
        homeLabel="Back to the overview"
      />
    );
  }
}
