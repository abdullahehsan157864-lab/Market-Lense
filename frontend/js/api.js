/**
 * Market Lens — API Client & Auth Token Storage
 */
const MarketLensAPI = (() => {
  const TOKEN_KEY = "market_lens_jwt";

  function getToken() {
    return localStorage.getItem(TOKEN_KEY);
  }

  function setToken(token) {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  }

  async function request(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    const token = getToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;

    const resp = await fetch(path, { ...options, headers });
    if (resp.status === 401 && !path.includes("/api/auth/login")) {
      setToken(null);
      window.dispatchEvent(new CustomEvent("ml:unauthorized"));
    }

    const contentType = resp.headers.get("content-type") || "";
    if (!resp.ok) {
      let errMsg = `Request failed (${resp.status})`;
      try {
        const data = await resp.json();
        if (typeof data.detail === "string") errMsg = data.detail;
        else if (data.detail && data.detail.message) errMsg = data.detail.message;
      } catch (_) {}
      const err = new Error(errMsg);
      err.status = resp.status;
      throw err;
    }

    if (contentType.includes("application/json")) {
      return resp.json();
    }
    return resp.blob();
  }

  return {
    getToken,
    setToken,
    get: (path) => request(path, { method: "GET" }),
    post: (path, body) => request(path, { method: "POST", body: JSON.stringify(body || {}) }),
    put: (path, body) => request(path, { method: "PUT", body: JSON.stringify(body || {}) }),
    del: (path) => request(path, { method: "DELETE" }),
    async uploadRaw(path, fileOrBlob) {
      const headers = { "Content-Type": "application/octet-stream" };
      const token = getToken();
      if (token) headers["Authorization"] = `Bearer ${token}`;
      const resp = await fetch(path, { method: "POST", headers, body: fileOrBlob });
      if (resp.status === 401) {
        setToken(null);
        window.dispatchEvent(new CustomEvent("ml:unauthorized"));
      }
      if (!resp.ok) {
        let errMsg = `Upload failed (${resp.status})`;
        try {
          const data = await resp.json();
          if (typeof data.detail === "string") errMsg = data.detail;
        } catch (_) {}
        throw new Error(errMsg);
      }
      return resp.json();
    },
    async downloadExport(payload, filename) {
      const blob = await request("/api/research/export", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    },
    async downloadGet(path, filename) {
      const blob = await request(path, { method: "GET" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    },
  };
})();
