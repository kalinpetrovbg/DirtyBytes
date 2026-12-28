// Retry the current operation once, keeping the decoded image alive for CPU inference.
export class Backend {
  constructor(load, onFallback) {
    this.load = load;
    this.onFallback = onFallback;
    this.gpu = false;
  }

  async start(preferGPU, gpu = globalThis.navigator?.gpu) {
    if (preferGPU && gpu) {
      try {
        const adapter = await gpu.requestAdapter();
        if (adapter && !adapter.isFallbackAdapter && !adapter.info?.isFallbackAdapter) {
          await this.load("webgpu", adapter);
          this.gpu = true;
          return;
        }
      } catch {
        this.onFallback();
      }
    }
    await this.load("wasm");
  }

  async run(operation) {
    try {
      return await operation();
    } catch (error) {
      if (!this.gpu) throw error;
      this.gpu = false;
      this.onFallback();
      await this.load("wasm");
      return operation();
    }
  }
}
