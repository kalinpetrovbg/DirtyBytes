const reloadKey = "dirtybytes-isolation-reload";

async function prepareThreads() {
  if (self.crossOriginIsolated || !navigator.serviceWorker) return false;
  // Reload only before the app starts, and at most once in this tab if isolation fails.
  try {
    if (sessionStorage.getItem(reloadKey)) return false;
    await Promise.race([
      navigator.serviceWorker.register(
        new URL("./isolation-worker.js", import.meta.url),
      ),
      new Promise((resolve) => setTimeout(resolve, 4000)),
    ]);
    if (!navigator.serviceWorker.controller) {
      await new Promise((resolve) => {
        const finish = () => {
          clearTimeout(timeout);
          navigator.serviceWorker.removeEventListener(
            "controllerchange",
            finish,
          );
          resolve();
        };
        const timeout = setTimeout(finish, 4000);
        navigator.serviceWorker.addEventListener("controllerchange", finish);
        if (navigator.serviceWorker.controller) finish();
      });
    }
    if (navigator.serviceWorker.controller) {
      sessionStorage.setItem(reloadKey, "1");
      location.reload();
      return true;
    }
  } catch (error) {
    console.info("Multithreading is unavailable; using one CPU thread.", error);
  }
  return false;
}

if (!(await prepareThreads())) await import("./app.js");
