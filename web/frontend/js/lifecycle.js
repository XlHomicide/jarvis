// View lifecycle helpers: the router keeps visited tabs mounted, so polling must pause while a tab is hidden.
export function poller(fn, ms) {
  let t = null;
  const start = () => { if (t) return; fn(); t = setInterval(fn, ms); };
  const stop = () => { clearInterval(t); t = null; };
  return { start, stop };
}
// dispose: called when the view is destroyed; onShow/onHide: called when the tab is shown/hidden
export function lifecycle(dispose, { onShow, onHide } = {}) {
  const f = () => dispose();
  f.onShow = onShow; f.onHide = onHide;
  return f;
}
