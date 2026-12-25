try {
  if (localStorage.getItem("ga-theme") === "dark") {
    document.documentElement.dataset.theme = "dark";
  }
} catch (_) {}
