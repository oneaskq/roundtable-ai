/* The server owns format and OCR validation. Prepare only a temporary
   upload; neither the library original nor the camera roll is changed. */
(() => {
  "use strict";
  const limit = 2 * 1024 * 1024;
  const officeLimit = 8 * 1024 * 1024;
  const photoLimit = 24 * 1024 * 1024;
  const imageName = /\.(?:png|jpe?g|webp|hei[cf]|avif)$/iu;
  const imageType = /^image\/(?:png|jpeg|webp|hei[cf]|avif)$/iu;
  const native = /\.(?:png|jpe?g)$/iu;
  const isImage = file => imageName.test(file.name) || imageType.test(file.type);
  const unsupported = "暂时读不了这张图片，请用 JPG、PNG 或清晰的截图。";

  function validate(file, photosOnly) {
    if (!file.size) return "文件为空，请重新选择。";
    if (isImage(file)) {
      if (file.size > photoLimit) return "图片超过 24 MB，请先裁剪需要的部分。";
    } else if (photosOnly || /^image\//i.test(file.type)) return unsupported;
    else if (/\.ppt$/iu.test(file.name)) return "请将旧版 PPT 另存为 PPTX 后再上传。";
    else if (/\.xls$/iu.test(file.name)) return "请将旧版 Excel 另存为 XLSX 后再上传。";
    else if (!/\.(?:txt|md|csv|json|docx|xlsx|pptx|pdf|py|js|css|html)$/iu.test(file.name)) return "暂不支持这种文件，可改用粘贴文字。";
    else if (/\.(?:pptx|docx|xlsx|pdf)$/iu.test(file.name)) {
      if (file.size > officeLimit) return "办公文件超过 8 MB，请拆分后再上传。";
    } else if (file.size > limit) return "文件超过 2 MB，请拆分后再上传。";
    return "";
  }

  function check(signal) {
    if (signal?.aborted) throw new DOMException("已取消", "AbortError");
  }
  async function decode(file) {
    if (typeof createImageBitmap === "function") {
      try { return await createImageBitmap(file, {imageOrientation:"from-image"}); }
      catch { /* Some browsers decode more camera formats with an image element. */ }
    }
    const url = URL.createObjectURL(file);
    try {
      const image = new Image();
      image.src = url;
      await image.decode();
      return image;
    } finally { URL.revokeObjectURL(url); }
  }

  // Bound header reads even for JPEGs with large EXIF blocks. This is only
  // a sizing hint. The server still validates the image format and dimensions.
  async function dimensions(file) {
    if (file.size < 24 || typeof file.arrayBuffer !== "function") return null;
    const bytes = new DataView(await file.slice(0,256 * 1024).arrayBuffer());
    if (bytes.getUint32(0) === 0x89504e47 && bytes.getUint32(12) === 0x49484452) {
      return [bytes.getUint32(16),bytes.getUint32(20)];
    }
    if (bytes.getUint16(0) !== 0xffd8) return null;
    let i = 2;
    while (i + 9 < bytes.byteLength && bytes.getUint8(i) === 0xff) {
      while (i < bytes.byteLength && bytes.getUint8(i) === 0xff) i++;
      if (i + 7 >= bytes.byteLength) break;
      const marker = bytes.getUint8(i++);
      if (marker === 0xda || marker === 0xd9) break;
      const size = bytes.getUint16(i);
      if (size < 2) break;
      if (marker >= 0xc0 && marker <= 0xcf && ![0xc4,0xc8,0xcc].includes(marker) && size >= 8) {
        return [bytes.getUint16(i + 5),bytes.getUint16(i + 3)];
      }
      i += size;
    }
    return null;
  }

  // Keep only a small raster in this page. Serial decoding bounds memory
  // when a user selects several camera photos at once. Unsupported formats
  // get the ordinary type badge and may still be converted for upload.
  const thumbnails = new WeakMap();
  let decoding = Promise.resolve();
  function thumbnail(file) {
    if (!file || !isImage(file) || !window.createImageBitmap) return null;
    if (thumbnails.has(file)) return thumbnails.get(file);
    const preview = decoding.then(async () => {
      const size = await dimensions(file);
      if (!size || !size[0] || !size[1] || size[0]*size[1] > 24000000 || Math.max(...size)>12000) return null;
      const scale = Math.min(1,96 / Math.min(...size),512 / Math.max(...size));
      const image = await createImageBitmap(file,{imageOrientation:"from-image",
        resizeWidth:Math.max(1,Math.round(size[0]*scale)),resizeHeight:Math.max(1,Math.round(size[1]*scale))});
      try {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = 96;
        const side = Math.min(image.width,image.height);
        canvas.getContext("2d").drawImage(image,(image.width-side)/2,(image.height-side)/2,side,side,0,0,96,96);
        return canvas.toDataURL("image/png");
      } finally { image.close(); }
    }).catch(() => null);
    decoding = preview.then(() => {});
    thumbnails.set(file,preview);
    return preview;
  }

  function badge(file, preview) {
    const mark = document.createElement("span");
    mark.className = "attachment-badge";
    mark.setAttribute("aria-hidden","true");
    const format = /\.(pdf|md|csv|docx|xlsx|pptx|txt|json|py|js|css|html)$/iu.exec(file.name || "")?.[1];
    mark.dataset.format = file.kind === "web" ? "网页" : file.metadata?.user_corrected ? "校" :
      format ? format.toUpperCase() : isImage(file) || file.metadata?.ocr ? "图片" : "文本";
    preview?.then(url => {
      if (!url || !mark.isConnected) return;
      const img = document.createElement("img");
      img.alt = ""; img.src = url;
      mark.append(img);
    });
    return mark;
  }

  async function prepare(file, signal) {
    check(signal);
    if (!isImage(file)) return file;
    let image, surface;
    try {
      const [w,h] = await dimensions(file) || [0,0];
      check(signal);
      if (file.size > photoLimit || w * h > 65000000) throw new Error("size");
      if (native.test(file.name) && file.size <= limit && w * h <= 24000000 && Math.max(w,h) <= 10000) return file;
      image = await decode(file);
      check(signal);
      const width = image.naturalWidth || image.width;
      const height = image.naturalHeight || image.height;
      if (!width || !height || width * height > 65000000) throw new Error("size");
      surface = document.createElement("canvas");
      // A tall screenshot loses its small print if compressed like a square
      // photo. Keep the narrow side legible within the same canvas budget.
      const long = Math.max(width,height) >= 3 * Math.min(width,height);
      const passes = long ? [[9600,.93], [8000,.88], [6000,.82], [4200,.76]] :
        [[2880,.92], [2400,.87], [1920,.84], [1600,.76]];
      for (const [edge, quality] of passes) {
        check(signal);
        const pixels = long ? 7500000 * (edge / 9600) ** 2 : edge ** 2;
        const factor = Math.min(1,edge / Math.max(width,height),Math.sqrt(pixels / (width * height)));
        surface.width = Math.max(1,Math.round(width * factor));
        surface.height = Math.max(1,Math.round(height * factor));
        const context = surface.getContext("2d",{alpha:false});
        context.imageSmoothingQuality = "high";
        context.fillStyle = "#fff";
        context.fillRect(0,0,surface.width,surface.height);
        context.drawImage(image,0,0,surface.width,surface.height);
        const preferPNG = long && edge === passes[0][0] && /\.png$/iu.test(file.name);
        for (const type of preferPNG ? ["image/png","image/jpeg"] : ["image/jpeg"]) {
          const blob = await new Promise(resolve => surface.toBlob(resolve,type,quality));
          check(signal);
          if (blob?.type === type && blob.size && blob.size <= limit) {
            const name = (file.name.replace(/\.[^.]+$/u,"") || "照片") + (type === "image/png" ? ".png" : ".jpg");
            return new File([blob],name,{type:blob.type});
          }
        }
      }
      throw new Error("size");
    } catch (error) {
      if (error.name === "AbortError") throw error;
      throw new Error(error.message === "size" ? "图片太大，请只截取需要识别的内容。" : unsupported);
    } finally {
      image?.close?.();
      if (surface) { surface.width = 0; surface.height = 0; }
    }
  }
  // Anchor to the whole composer, so the tray is clear of multiline input.
  // The keyboard may shrink or pan the visual viewport independently.
  function placeMenu(panel, anchor) {
    const rect = anchor.getBoundingClientRect(), view = window.visualViewport;
    const top = view?.offsetTop || 0, left = view?.offsetLeft || 0;
    const bottom = top + (view?.height || innerHeight), right = left + (view?.width || innerWidth);
    // A mobile sheet stays above the visual keyboard, including during
    // keyboard dismissal. The wide-screen popup follows the composer.
    if (getComputedStyle(panel).getPropertyValue("--picker-sheet").trim() === "1") {
      panel.style.setProperty("--sheet-bottom", Math.max(0, innerHeight - bottom) + "px");
      panel.style.setProperty("--sheet-height", Math.max(48, bottom - top - 8) + "px");
      return;
    }
    const above = rect.top - top - 14, below = bottom - rect.bottom - 14;
    const natural = panel.scrollHeight + 2;
    const up = above >= natural || above > below;
    const height = Math.min(natural, Math.max(48, up ? above : below));
    const y = up ? rect.top - height - 6 : rect.bottom + 6;
    panel.style.setProperty("--picker-height", height + "px");
    panel.style.setProperty("--picker-top", Math.max(top + 4, Math.min(y, bottom - height - 4)) + "px");
    panel.style.setProperty("--picker-left", Math.max(left + 8, Math.min(rect.left, right - panel.offsetWidth - 8)) + "px");
  }
  function bindPickerDismiss(dialog, close) {
    const grip = dialog.querySelector(".picker-grip");
    grip.addEventListener("click", close);
    dialog.addEventListener("cancel", event => { event.preventDefault(); close(); });
    // Releasing a drag that began on an action, in the list or over an
    // input must not dismiss the sheet. The backdrop requires a full tap.
    let press = null;
    const outside = event => {
      if (event.target !== dialog) return false;
      const box = dialog.getBoundingClientRect();
      return event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom;
    };
    dialog.addEventListener("pointerdown", event => {
      press = null;
      const backdrop = outside(event);
      const handle = event.target === grip || (event.target.closest(".dialog-heading") && !event.target.closest("button"));
      if (event.isPrimary && (backdrop || (event.pointerType === "touch" && handle && !dialog.scrollTop)))
        press = {id:event.pointerId, x:event.clientX, y:event.clientY, backdrop};
    });
    dialog.addEventListener("pointercancel", () => { press = null; });
    dialog.addEventListener("pointerup", event => {
      const start = press;
      press = null;
      if (start?.id !== event.pointerId) return;
      const dx = Math.abs(event.clientX - start.x), dy = event.clientY - start.y;
      if (start.backdrop ? (outside(event) && dx < 10 && Math.abs(dy) < 10) : (dy >= 60 && dy > dx)) close();
    });
  }
  // Only use the files a user pastes or drops into this editor. Rich text
  // often carries an image alongside its text. Keep native text insertion
  // (including cursor position and undo) in that case.
  function bindTransfers(area, input, {hint, receive, blocked, notify}) {
    const panel = document.createElement("div");
    panel.className = "attachment-drop";
    panel.hidden = true;
    const title = document.createElement("strong");
    title.textContent = "松开即可添加材料";
    const detail = document.createElement("span");
    detail.textContent = hint;
    panel.append(title,detail);
    area.append(panel);
    const reset = () => {panel.hidden = true;};
    const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes("Files");
    const accept = files => {
      if (!files?.length) return;
      const message = blocked();
      if (message) notify(message);
      else receive(Array.from(files));
    };
    input.addEventListener("paste", e => {
      const clipboard = e.clipboardData;
      if (e.defaultPrevented || !clipboard?.files?.length || clipboard.getData("text/plain")) return;
      e.preventDefault();
      accept(clipboard.files);
    });
    for (const type of ["dragenter","dragover"]) area.addEventListener(type, e => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      panel.hidden = Boolean(blocked());
      e.dataTransfer.dropEffect = panel.hidden ? "none" : "copy";
    });
    area.addEventListener("dragleave", e => {if (!area.contains(e.relatedTarget)) reset();});
    area.addEventListener("drop", e => {
      reset();
      if (e.defaultPrevented || !hasFiles(e)) return;
      e.preventDefault();
      accept(e.dataTransfer.files);
    });
    window.addEventListener("blur", reset);
    window.addEventListener("dragend", reset);
    window.addEventListener("drop", reset);
    return reset;
  }
  window.RoundtableAttachments = Object.freeze({validate,isImage,prepare,placeMenu,bindPickerDismiss,bindTransfers,thumbnail,badge});
})();
