/* The front end talks to the Hub API only; it never connects to MySQL (R8). */
const HUB_API_BASE = window.location.port === "8000"
  || window.location.hostname.endsWith(".devtunnels.ms")
  ? window.location.origin + "/api"
  : "http://127.0.0.1:8000/api";
const ACTIVE_USER_KEY = "dnsc-clearance-active-user";
let sessionTerminationStarted = false;

function storedUserId() {
  try {
    const user = JSON.parse(sessionStorage.getItem("user") || "null");
    return user && user.id != null ? String(user.id) : null;
  } catch (error) {
    return null;
  }
}

function loginPageUrl() {
  return location.pathname.indexOf("/modules/") !== -1
    ? "../../../index.html#login"
    : "index.html#login";
}

function clearBrowserSession(notice) {
  const userId = storedUserId();
  sessionStorage.clear();
  if (notice) sessionStorage.setItem("loginNotice", notice);
  if (userId && localStorage.getItem(ACTIVE_USER_KEY) === userId) {
    localStorage.removeItem(ACTIVE_USER_KEY);
  }
}

function revokeServerSession(token) {
  if (!token) return;
  fetch(HUB_API_BASE + "/auth/logout", {
    method: "POST",
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json"
    },
    body: "{}",
    cache: "no-store",
    keepalive: true
  }).then(function (response) {
    if (!response.ok && response.status !== 401) {
      console.error("Unable to revoke the previous Hub session:", response.status);
    }
  }).catch(function (error) {
    console.error("Unable to revoke the previous Hub session:", error);
  });
}

function endSessionInThisTab(notice) {
  if (sessionTerminationStarted) return;
  sessionTerminationStarted = true;
  const token = sessionStorage.getItem("token");
  revokeServerSession(token);
  clearBrowserSession(notice);
  location.replace(loginPageUrl());
}

function ensureCurrentBrowserUser() {
  const token = sessionStorage.getItem("token");
  if (!token) return;
  const userId = storedUserId();
  if (!userId) {
    clearBrowserSession("Your session could not be identified. Please sign in again.");
    location.replace(loginPageUrl());
    throw new Error("Your session could not be identified. Please sign in again.");
  }
  const activeUserId = localStorage.getItem(ACTIVE_USER_KEY);
  if (!activeUserId) {
    localStorage.setItem(ACTIVE_USER_KEY, userId);
  } else if (activeUserId !== userId) {
    endSessionInThisTab("You were signed out because another account is active in this browser.");
    throw new Error("Another account is active in this browser. Please sign in again.");
  }
}

function establishBrowserSession(result) {
  if (!result || !result.token || !result.user || result.user.id == null) {
    throw new Error("The Hub returned an incomplete sign-in response.");
  }
  const oldToken = sessionStorage.getItem("token");
  const oldUserId = storedUserId();
  const userId = String(result.user.id);
  try {
    localStorage.setItem(ACTIVE_USER_KEY, userId);
  } catch (error) {
    revokeServerSession(result.token);
    throw new Error("This browser must allow local storage to sign in securely.");
  }
  sessionStorage.setItem("token", result.token);
  sessionStorage.setItem("role", result.user.role);
  sessionStorage.setItem("user", JSON.stringify(result.user));
  if (oldToken && oldUserId && oldUserId !== userId) revokeServerSession(oldToken);
}

window.addEventListener("storage", function (event) {
  if (event.storageArea !== localStorage || event.key !== ACTIVE_USER_KEY) return;
  const token = sessionStorage.getItem("token");
  const userId = storedUserId();
  if (token && userId && event.newValue !== userId) {
    endSessionInThisTab("You were signed out because another account is active in this browser.");
  }
});

async function hubRequest(method, path, body) {
  ensureCurrentBrowserUser();
  const token = sessionStorage.getItem("token");
  const headers = token ? { Authorization: "Bearer " + token } : {};
  const options = {
    method,
    headers: headers,
    cache: "no-store"
  };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(HUB_API_BASE + path, options);
  } catch (error) {
    throw new Error(
      "The Hub API request could not be completed. Confirm the API is running, that FRONTEND_ORIGINS includes this site's origin, and reload the page."
    );
  }
  if (!res.ok) {
    let message = "Hub API error " + res.status;
    let code = "";
    try {
      const error = await res.json();
      if (error.error) message = error.error;
      if (typeof error.code === "string") code = error.code;
    } catch (parseError) {
      message = "Hub API error " + res.status;
    }
    const apiError = new Error(message);
    apiError.status = res.status;
    apiError.code = code;
    throw apiError;
  }
  if (res.status === 204) return null;
  return res.json();
}

const HubApi = {
  login: (credentials) => hubRequest("POST", "/auth/login", credentials),
  register: (details) => hubRequest("POST", "/auth/register", details),
  establishSession: establishBrowserSession,
  clearSession: clearBrowserSession,
  me: () => hubRequest("GET", "/auth/me"),
  logout: async () => {
    try {
      return await hubRequest("POST", "/auth/logout", {});
    } finally {
      clearBrowserSession();
    }
  },
  myStatus: () => hubRequest("GET", "/students/me/clearance"),
  mySlip: () => hubRequest("GET", "/slips/me"),
  deadline: () => hubRequest("GET", "/deadline"),
  events: () => hubRequest("GET", "/events"),
  createCalendarEvent: (details) => hubRequest("POST", "/admin/events", details),
  updateCalendarEvent: (eventId, details) => hubRequest("PUT", "/admin/events/" + encodeURIComponent(eventId), details),
  deleteCalendarEvent: (eventId) => hubRequest("DELETE", "/admin/events/" + encodeURIComponent(eventId)),
  officeQueue: (office, status) => hubRequest("GET", "/offices/" + encodeURIComponent(office) + "/students" + (status ? "?status=" + encodeURIComponent(status) : "")),
  signOff: (studentId, office, reason, slip) => hubRequest("POST", "/clearance/" + encodeURIComponent(studentId) + "/" + encodeURIComponent(office) + "/signoff", Object.assign({ reason }, slip || {})),
  placeHold: (studentId, office, reason) => hubRequest("POST", "/clearance/" + encodeURIComponent(studentId) + "/" + encodeURIComponent(office) + "/hold", { reason }),
  holdSummary: () => hubRequest("GET", "/admin/hold-summary"),
  automationStatus: () => hubRequest("GET", "/admin/automation"),
  imports: () => hubRequest("GET", "/imports"),
  auditLog: () => hubRequest("GET", "/audit"),
  history: () => hubRequest("GET", "/history"),
  adminUsers: () => hubRequest("GET", "/admin/users"),
  createAdminUser: (details) => hubRequest("POST", "/admin/users", details),
  updateAdminUser: (userId, details) => hubRequest("PUT", "/admin/users/" + encodeURIComponent(userId), details),
  resetAdminUserPassword: (userId, password) => hubRequest("POST", "/admin/users/" + encodeURIComponent(userId) + "/password", { password }),
  report: (format) => hubRequest("GET", "/reports/clearance?format=" + encodeURIComponent(format)),
  downloadReport: async (format) => {
    ensureCurrentBrowserUser();
    const token = sessionStorage.getItem("token");
    const res = await fetch(HUB_API_BASE + "/reports/clearance?format=" + encodeURIComponent(format), {
      headers: token ? { Authorization: "Bearer " + token } : {},
      cache: "no-store"
    });
    if (!res.ok) throw new Error("Report download failed with status " + res.status);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "clearance-report." + format;
    link.click();
    URL.revokeObjectURL(url);
  },
  verifySlip: (values) => {
    const token = values && typeof values.token === "string" ? values.token.trim() : "";
    const hasCode = values && typeof values.code === "string" && values.code.trim();
    if (!hasCode && /^ECH-[A-Z0-9]{6,12}$/i.test(token)) {
      return hubRequest("POST", "/slips/verify", { code: token.toUpperCase() });
    }
    return hubRequest("POST", "/slips/verify", values);
  },
  registerCard: (cardId, studentNumber) => hubRequest("POST", "/cards/register", { card_id: cardId, student_number: studentNumber }),
  verifyCard: (cardId) => hubRequest("POST", "/cards/verify", { card_id: cardId }),
  syncRegistrar: () => hubRequest("POST", "/admin/sync-registrar", {}),
  uploadImport: async (file, manifest) => {
    ensureCurrentBrowserUser();
    const token = sessionStorage.getItem("token");
    const headers = token ? { Authorization: "Bearer " + token } : {};
    const data = new FormData();
    data.append("file", file);
    data.append("manifest", manifest);
    const res = await fetch(HUB_API_BASE + "/admin/import", { method: "POST", headers: headers, body: data, cache: "no-store" });
    const result = await res.json();
    if (!res.ok) {
      const error = new Error(result.error || "Import request failed with status " + res.status);
      error.status = res.status;
      error.code = result.code || "";
      throw error;
    }
    return result;
  }
};

/* Where each signed-in user lands. `root` is the path from the current page back to the project root. */
const OFFICE_PAGES = { library: "library", accounting: "accounting", registrar: "registrar", "student-affairs": "student-affairs" };
function homeFor(user, root) {
  if (user.role === "student") return root + "modules/student/student.html";
  if (user.role === "admin") return root + "modules/admin/admin.html";
  const page = user.role === "staff" ? OFFICE_PAGES[user.office_code] : undefined;
  return page ? root + "modules/" + page + "/" + page + ".html" : root + "index.html#login";
}
