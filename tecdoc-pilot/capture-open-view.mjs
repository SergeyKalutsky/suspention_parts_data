import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";

export async function captureOpenView(sky, directory, name) {
  if (!/^[a-z0-9][a-z0-9-]*$/i.test(name)) {
    throw new Error("Use a capture name such as oe-01 or fitment-02");
  }
  const targets = (await sky.list_windows()).filter(({ title }) => title.startsWith("Autopoisk —"));
  if (targets.length !== 1) throw new Error("Expected one open Autopoisk RDP window");
  const [window] = targets;
  const { screenshots: [frame] } = await sky.get_window_state({ window });
  const prefix = "data:image/jpeg;base64,";
  if (frame?.width !== 1920 || frame?.height !== 1080 || !frame.url.startsWith(prefix)) {
    throw new Error("Expected a visible 1920 × 1080 Autopoisk capture");
  }
  await mkdir(directory, { recursive: true });
  const destination = join(directory, name + ".jpeg");
  await writeFile(destination, Buffer.from(frame.url.slice(prefix.length), "base64"), { flag: "wx" });
  return destination;
}
