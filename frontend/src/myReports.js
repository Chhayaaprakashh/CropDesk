// Remembers the reference IDs of reports sent from this device (browser storage), so a farmer can find them again.
const KEY = "cd_my_reports";

export function getMyReports() {
  try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch { return []; }
}

export function addMyReport(id) {
  try {
    const list = getMyReports().filter((x) => x.id !== id);
    list.unshift({ id, at: new Date().toISOString() });
    localStorage.setItem(KEY, JSON.stringify(list.slice(0, 10)));
  } catch { /* storage unavailable: ignore */ }
}
