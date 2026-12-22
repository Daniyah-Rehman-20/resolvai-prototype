// Preview requests use the same HTTPS origin through the restricted reverse proxy.
export function resolveApiBase(value: string, location?: Pick<Location, "hostname" | "port">) {
  if (value === "/api") {
    // Preserve the existing SSH-forwarded localhost:3000 demo.
    if (location?.hostname === "localhost" && location.port === "3000") {
      return "http://localhost:8000";
    }
    return "/api";
  }
  return (/^https?:\/\//i.test(value) ? value : `https://${value}`).replace(/\/$/, "");
}
