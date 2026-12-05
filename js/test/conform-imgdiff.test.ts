// pk-conform: reference image comparison (K5 d): YIQ distance 0.1, at most 0.5 % of pixels.
import assert from "node:assert/strict";
import { test } from "node:test";

import { compareImages, diffImages, MAX_DIFF_RATIO, type Image } from "../src/conform/imgdiff.ts";
import { decodePng, encodePng } from "../src/conform/png.ts";
import { refimgPath, REFIMG_SHOTS, shotsFor } from "../src/conform/refimg.ts";

// A zone-like picture: page colour, a navy bar, a line of "text" with soft edges.
function specimen(width = 200, height = 100): Image {
  const data = new Uint8Array(width * height * 4);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 4;
      let rgb = [248, 250, 252];
      if (y >= 10 && y < 30) rgb = [10, 47, 77];
      if (y >= 50 && y < 56 && x % 12 < 8) rgb = [31, 41, 55];
      if (y >= 50 && y < 56 && x % 12 === 8) rgb = [140, 145, 152]; // anti-aliased edge
      data.set([...rgb, 255], i);
    }
  }
  return { width, height, data };
}

function paint(img: Image, count: number, rgb: [number, number, number], startY = 70): Image {
  const data = new Uint8Array(img.data);
  let n = 0;
  for (let y = startY; y < img.height && n < count; y++) {
    for (let x = 0; x < img.width && n < count; x++, n++) data.set([...rgb, 255], (y * img.width + x) * 4);
  }
  return { ...img, data };
}

test("PNG round trip keeps every pixel", () => {
  const img = specimen();
  const back = decodePng(encodePng(img));
  assert.equal(back.width, img.width);
  assert.equal(back.height, img.height);
  assert.deepEqual(back.data, img.data);
});

test("unchanged specimen passes with no differing pixel", () => {
  const img = specimen();
  const result = compareImages(decodePng(encodePng(img)), img);
  assert.equal(result.ok, true);
  assert.equal(result.differing, 0);
});

test("a deviation below 0.5 % passes, above fails", () => {
  const img = specimen();
  const total = img.width * img.height;
  const below = paint(img, Math.floor(total * MAX_DIFF_RATIO) - 1, [255, 0, 0]);
  const above = paint(img, Math.floor(total * MAX_DIFF_RATIO) + 2, [255, 0, 0]);
  assert.equal(compareImages(below, img).ok, true);
  const failed = compareImages(above, img);
  assert.equal(failed.ok, false);
  assert.ok(failed.ratio > MAX_DIFF_RATIO);
});

test("a seeded colour change of the bar fails", () => {
  const img = specimen();
  const data = new Uint8Array(img.data);
  for (let i = 10 * img.width * 4; i < 30 * img.width * 4; i += 4) data.set([200, 30, 30], i);
  const result = compareImages({ ...img, data }, img);
  assert.equal(result.ok, false);
  assert.ok(result.ratio > 0.19);
});

test("a colour step below the YIQ threshold is not counted", () => {
  const img = specimen();
  const data = new Uint8Array(img.data);
  for (let i = 10 * img.width * 4; i < 30 * img.width * 4; i += 4) data.set([12, 49, 79], i);
  assert.equal(diffImages({ ...img, data }, img).differing, 0);
});

test("anti-aliased edge pixels that moved are not counted", () => {
  const img = specimen();
  const data = new Uint8Array(img.data);
  for (let y = 50; y < 56; y++) {
    for (let x = 0; x < img.width; x++) {
      if (x % 12 === 8) data.set([200, 202, 205, 255], (y * img.width + x) * 4);
    }
  }
  assert.equal(diffImages({ ...img, data }, img).differing, 0);
});

test("other sizes never match", () => {
  const result = compareImages(specimen(200, 100), specimen(200, 101));
  assert.equal(result.ok, false);
  assert.equal(result.sizeMismatch, true);
});

test("damaged PNG data is refused", () => {
  const png = encodePng(specimen());
  assert.throws(() => decodePng(png.subarray(0, 40)), /PNG/);
  const bad = new Uint8Array(png);
  bad[0] = 0;
  assert.throws(() => decodePng(bad), /PNG/);
});

test("reference images live per Playwright version, platform and module", () => {
  assert.equal(
    refimgPath({ playwright: "1.65.1", platform: "linux-arm64", module: "flow", shot: "switcher-open", theme: "dark" }),
    "refimg/1.65.1/linux-arm64/flow/switcher-open-dark.png",
  );
  assert.deepEqual(
    REFIMG_SHOTS.map((s) => s.name),
    ["brand-rest", "switcher-closed", "switcher-open", "footer-rest", "account-open", "panel-rest"],
  );
  assert.throws(
    () => refimgPath({ playwright: "1.65.1", platform: "../x", module: "flow", shot: "brand-rest", theme: "light" }),
    /platform/,
  );
});

test("the panel shot belongs to the modules with a module panel only", () => {
  assert.ok(shotsFor("work").some((s) => s.name === "panel-rest"));
  assert.ok(!shotsFor("flow").some((s) => s.name === "panel-rest"));
  assert.equal(shotsFor("flow").length, REFIMG_SHOTS.length - 1);
  assert.equal(
    refimgPath({ playwright: "1.65.1", platform: "linux-amd64", module: "work", shot: "panel-rest", theme: "light" }),
    "refimg/1.65.1/linux-amd64/work/panel-rest-light.png",
  );
  assert.throws(
    () => refimgPath({ playwright: "1.65.1", platform: "linux-amd64", module: "flow", shot: "panel-rest", theme: "light" }),
    /no shot/,
  );
});
