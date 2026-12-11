import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";

// Coordinates belong to the full-screen 1920 × 1080 Autopoisk layout.
const steps = [
  { view: "TecDoc header", click: [320, 55] },
  { view: "Article search focused, Similar unchecked", text: "2113209313" },
  { view: "Search field shows 2113209313", click: [570, 55] },
  { view: "Manufacturer results for 2113209313", click: [460, 246], wait: 2500 },
  { view: "Expanded results, first row TRUCKTEC 02.30.175", click: [470, 389] },
  { view: "TRUCKTEC 02.30.175, Technical Details", save: "technical", click: [763, 229] },
  { view: "Original Information, six Mercedes-Benz rows", save: "oe", click: [964, 227] },
  { view: "Fitment top, first two rows 211.004", save: "fitment-01", drag: [1910, 248, 435] },
  { view: "Fitment middle, overlapping sedan rows", save: "fitment-02", drag: [1910, 540, 1033] },
  { view: "Fitment bottom, last row 211.272", save: "fitment-03", drag: [1910, 740, 35] },
  { view: "Fitment scrolled back to the tabs", click: [1097, 229] },
  { view: "Analogues top, first row ABAKUS", save: "analog-01", drag: [1910, 540, 1033] },
  { view: "Outer page bottom, analogue scrollbar exposed", drag: [1866, 500, 1049] },
  { view: "Analogue results bottom, last row VEMO", save: "analog-04" },
];

export async function beginCapture(sky, directory) {
  const windows = await sky.list_windows();
  const targets = windows.filter(({ title }) => title.startsWith("Autopoisk —"));
  if (targets.length !== 1) throw new Error("Expected one open Autopoisk RDP window");
  const [{ id, app }] = targets;
  const window = await sky.get_window({ id, app });
  await sky.activate_window({ window });
  await mkdir(directory, { recursive: true });

  let state = await sky.get_window_state({ window });
  let index = 0;
  let busy = false;

  return {
    get expectedView() {
      return steps[index]?.view ?? null;
    },
    // Confirm the observed view before input. Abort on unexpected content.
    async advance(confirmedView) {
      const step = steps[index];
      if (busy || !step || step.view !== confirmedView || !state) {
        throw new Error("Capture step has no matching observed view");
      }
      const observation = state;
      const frame = observation.screenshots[0];
      if (frame?.width !== 1920 || frame?.height !== 1080) {
        throw new Error("Expected a 1920 × 1080 RDP capture");
      }
      const target = { window: observation.window, screenshotId: frame.id };
      busy = true;
      state = null;
      try {
        if (step.save) {
          const prefix = "data:image/jpeg;base64,";
          if (!frame.url.startsWith(prefix)) throw new Error("Expected a JPEG screenshot");
          const destination = join(directory, step.save + ".jpeg");
          await writeFile(destination, Buffer.from(frame.url.slice(prefix.length), "base64"));
        }
        if (step.click) {
          const [x, y] = step.click;
          await sky.click({ ...target, x, y });
        } else if (step.drag) {
          const [x, fromY, toY] = step.drag;
          await sky.drag({ ...target, from_x: x, from_y: fromY, to_x: x, to_y: toY });
        } else if (step.text) {
          // RDP dropped the modifier in Ctrl+A during the live replay.
          await sky.press_key({ window: target.window, key: "End" });
          for (let count = 0; count < 48; count += 1) {
            await sky.press_key({ window: target.window, key: "BackSpace" });
          }
          for (const digit of step.text) {
            await sky.press_key({ window: target.window, key: digit });
          }
        }
        index += 1;
        if (index < steps.length) {
          await new Promise(resolve => setTimeout(resolve, step.wait ?? 850));
          state = await sky.get_window_state({ window: target.window });
        }
      } finally {
        busy = false;
      }
      return { captured: step.save ?? null, expectedView: this.expectedView };
    },
  };
}
