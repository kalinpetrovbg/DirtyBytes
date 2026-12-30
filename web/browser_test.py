"""Run after building web/dist. Use real browser decoders with deterministic model results."""
import functools
import http.server
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def run(browser, url, folder):
    page = browser.new_page(service_workers="block")
    page.set_default_timeout(10000)
    page.on("pageerror", lambda error: print(error))
    page.add_init_script("""
        window.showDirectoryPicker = undefined;
        window.predictions = 0;
        window.terminations = 0;
        window.Worker = class {
          terminate() { window.terminations++; }
          postMessage({type, bitmap, singleThread, preferGPU}) {
            if (type === 'endSequence') return;
            if (type === 'load') {
              this.gpu = preferGPU && !singleThread;
              if (window.terminations) this.onmessage({data: {result: {threads: 1, gpu:this.gpu}}});
              return;
            }
            if (this.gpu) {
              window.gpuFailed = true;
              this.onerror({message: "Simulated GPU worker crash"});
              return;
            }
            window.predictions++;
            const ctx = new OffscreenCanvas(1,1).getContext('2d');
            ctx.drawImage(bitmap, 0, 0, 1, 1);
            bitmap.close();
            const bright = ctx.getImageData(0,0,1,1).data[0] > 200;
            const result = {falconsai: bright ? 0.6 : 0.1, nudenet: 0.1,
                            falconsai_center: 0.9, falconsai_middle: 0.7};
            if (window.hold) {
              window.release = () => { window.hold = false; this.onmessage({data: {result}}); };
            } else this.onmessage({data: {result}});
          }
        };
    """)
    page.add_init_script("sessionStorage.setItem('dirtybytes-isolation-reload', '1')")
    page.goto(url)
    expect(page.locator("#chooseFolder")).to_be_enabled()
    page.locator('input[value="both"] + span').click()
    page.locator("#folder").set_input_files(folder)
    page.locator("#start").click()
    page.locator("#stop").click()
    expect(page.locator("#state")).to_have_text("Stopped")
    assert page.evaluate("terminations") == 1
    page.evaluate("window.hold = true")
    for attempt in range(2):
        page.locator("#start").click()
        if not attempt:
            page.wait_for_function("typeof window.release === 'function'")
            page.locator("#pause").click()
            page.evaluate("window.release()")
            expect(page.locator("#state")).to_have_text("Paused")
            page.locator("#pause").click()
        expect(page.locator("#state")).to_have_text("Complete")
        assert page.locator("#reviewCount").inner_text() == "2", page.locator("#rows").inner_text()
        if not attempt:
            calls = page.evaluate("predictions")
            assert calls >= 5
        else:
            assert page.evaluate("predictions") == calls
            expect(page.locator("#reuse")).to_contain_text("AI skipped for 2 files")
    assert page.evaluate("window.gpuFailed")
    expect(page.locator("#engineInfo")).to_contain_text("CPU")
    video_row = page.locator("#rows tr").filter(has_text="test.webm")
    # Chromium can seek to the preceding frame at a timestamp boundary.
    match = re.search(r"00:00:(\d+\.\d+)", video_row.inner_text())
    assert match and 1 <= float(match[1]) <= 1.75
    video_row.get_by_text("Preview").click()
    expect(page.locator("#reveal")).to_be_enabled()
    assert abs(page.locator("#stage video").evaluate("v => v.currentTime") - float(match[1])) < .01
    expect(page.locator("#stage")).to_have_class("covered")
    page.locator("#reveal").click()
    assert page.locator("#stage video").evaluate("""v => {
        const ctx = new OffscreenCanvas(1,1).getContext("2d");
        ctx.drawImage(v, 0, 0, 1, 1);
        return v.controls && ctx.getImageData(0,0,1,1).data[0] > 200;
    }""")
    page.locator("#closePreview").click()
    page.locator("#rows tr").filter(has_text="test.gif").get_by_text("Preview").click()
    expect(page.locator("#stage img")).to_be_visible()
    expect(page.locator("#stage")).to_have_class("covered")
    page.keyboard.press("Escape")
    (folder / "copy.gif").write_bytes((folder / "test.gif").read_bytes())
    page.locator("#folder").set_input_files(folder)
    page.locator("#theme").click()
    assert page.evaluate("document.documentElement.classList.contains('dark') !== matchMedia('(prefers-color-scheme: dark)').matches")
    page.select_option("#videoMode", "quick")
    page.locator("#start").click()
    expect(page.locator("#state")).to_have_text("Complete")
    expect(page.locator("#normal")).to_have_text("1")
    expect(page.locator("#reviewCount")).to_have_text("2")
    expect(page.locator("#duplicates")).to_have_text("1 duplicate")
    page.select_option("#sort", "size_bytes")
    expect(page.locator("#rows tr").first).to_contain_text("test.webm")
    page.locator("#direction").click()
    expect(page.locator("#rows tr").first).to_contain_text(".gif")
    page.locator("#gallery").click()
    expect(page.locator("#rows canvas")).to_have_count(3)
    page.locator(".thumb").first.click()
    expect(page.locator("#stage")).to_have_class("covered")
    page.keyboard.press("Escape")
    page.locator("#gallery").click()
    page.select_option("#sort", "")
    with page.expect_download() as downloaded:
        page.locator("#htmlReport").click()
    report = browser.new_page()
    report.set_content(downloaded.value.path().read_text(encoding="utf-8"))
    expect(report.locator("#rows tr")).to_have_count(3)
    expect(report.locator("#summary")).to_contain_text("1 file analyses reused")
    report.locator("#search").fill("webm")
    expect(report.locator("#rows tr")).to_have_count(1)
    report.close()
    page.select_option("#filter", "Duplicates")
    expect(page.locator("#rows tr")).to_have_count(1)
    expect(page.locator("#rows")).to_contain_text("Duplicate of")
    page.locator("#rows").get_by_text("Mark as safe").click()
    page.select_option("#filter", "Safe")
    expect(page.locator("#rows")).to_contain_text("Safe · AI Review")
    page.locator("#minF").fill("90")
    expect(page.locator("#rows .empty")).to_be_visible()
    page.locator("#minF").fill("50")
    page.locator("#rows").get_by_text("Undo safe").click()
    expect(page.locator("#reviewCount")).to_have_text("2")
    # Exercise real directory handles in Chromium's origin-private filesystem.
    page.evaluate("window.showDirectoryPicker = () => navigator.storage.getDirectory()")
    page.locator("#resetFilters").click()
    boxes = page.locator("#rows input[type=checkbox]")
    expect(boxes).to_have_count(2)
    boxes.first.check()
    page.locator("#copySelected").click()
    page.wait_for_function("document.body.innerText.includes('Copied 1 flagged files')")
    assert page.evaluate("""async () => {
        async function files(dir) {
            let count = 0;
            for await (const entry of dir.values())
                count += entry.kind === 'directory' ? await files(entry) : 1;
            return count;
        }
        return files(await navigator.storage.getDirectory());
    }""") == 1
    page.locator("#rows").get_by_text("Mark as safe").first.click()
    expect(boxes).to_have_count(1)
    page.locator("#historyButton").click()
    expect(page.locator("#historyRows tr")).to_have_count(4)
    assert "test.gif" not in page.evaluate("localStorage.getItem('dirtybytes.history')")
    page.locator("#clearHistory").click()
    expect(page.locator("#historyRows")).to_contain_text("No scans recorded")
    page.keyboard.press("Escape")
    page.select_option("#threads", "2")
    page.locator("#exclude").fill("Cache, Work/Private")
    page.reload()
    expect(page.locator("#threads")).to_have_value("2")
    expect(page.locator("#exclude")).to_have_value("Cache, Work/Private")
    expect(page.locator("#videoMode")).to_have_value("quick")
    page.evaluate("window.terminations = 1")
    (folder / "broken.png").write_bytes(b"invalid")
    page.locator("#folder").set_input_files(folder)
    page.locator("#start").click()
    expect(page.locator("#state")).to_have_text("Complete")
    expect(page.locator("#reviewCount")).to_have_text("1")
    expect(page.locator("#errors")).to_have_text("1")
    assert "gif" not in page.evaluate("localStorage.getItem('dirtybytes.safe')")
    page.locator("#retry").click()
    expect(page.locator("#status")).to_contain_text("1 of 1 files")
    expect(page.locator("#processed")).to_have_text("4")
    expect(page.locator("#reviewCount")).to_have_text("1")
    page.evaluate("""() => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(["broken"], "dropped.png"));
      document.dispatchEvent(new DragEvent("drop", {dataTransfer:transfer}));
    }""")
    expect(page.locator("#selection")).to_contain_text("1 selected for scanning")


if __name__ == "__main__":
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=Path(__file__).parent / "dist")
    with tempfile.TemporaryDirectory() as temp, http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        folder = Path(temp)
        Image.new("RGB", (32, 32), "black").save(
            folder / "test.gif", save_all=True, duration=300,
            append_images=[Image.new("RGB", (32, 32), "white")])
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=64x48:r=8:d=4",
                        "-vf", "drawbox=color=white:t=fill:enable='between(t,1,1.75)'",
                        "-c:v", "libvpx", str(folder / "test.webm")], check=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
            run(browser, f"http://127.0.0.1:{server.server_port}", folder)
            browser.close()
        server.shutdown()
