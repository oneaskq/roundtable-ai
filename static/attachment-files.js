/* The server owns format and OCR validation. Prepare only a temporary
   upload; neither the library original nor the camera roll is changed. */
(() => {
  "use strict";
  const limit = 2 * 1024 * 1024;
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
    else if (!/\.(?:txt|md|csv|json|docx|pdf)$/iu.test(file.name)) return "暂不支持这种文件，可改用粘贴文字。";
    else if (file.size > limit) return "文件超过 2 MB，请拆分后再上传。";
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
  window.RoundtableAttachments = Object.freeze({validate,isImage,prepare});
})();
