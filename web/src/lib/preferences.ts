export const DEVELOPER_MODE_STORAGE_KEY = "nutripilot.developerMode";

export function getDeveloperMode(): boolean {
  try {
    return window.localStorage.getItem(DEVELOPER_MODE_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

export function setDeveloperMode(enabled: boolean): void {
  try {
    window.localStorage.setItem(DEVELOPER_MODE_STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    // Ignore storage quota or restricted context errors.
  }
}
