// Times are stored in UTC. They are shown in the user's time zone: Settings →
// Time zone, which follows the computer by default (the browser's own zone).
let displayTimeZone;

export function setDisplayTimeZone(zone) {
  try {
    if (zone) new Intl.DateTimeFormat(undefined, { timeZone: zone });
    displayTimeZone = zone || undefined;
  } catch {
    displayTimeZone = undefined;
  }
}

function format(value, options, empty) {
  if (!value) return empty;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString(undefined, { ...options, timeZone: displayTimeZone });
}

export const formatLocalTime = (value, empty = "—") => format(value, { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }, empty);
export const formatLocalDate = (value, empty = "—") => format(value, { year: "numeric", month: "2-digit", day: "2-digit" }, empty);
export const formatLocalClock = (value, empty = "—") => format(value, { hour: "2-digit", minute: "2-digit", second: "2-digit" }, empty);
