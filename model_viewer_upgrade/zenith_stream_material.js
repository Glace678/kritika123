// 【模块职责】选择、核对并上传授权材质和完整纹理 mip。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {
  ddsStatus, liveTextures, streamSession, textureBudget, textureBudgetStatus
} from '/zenith-stream-session.js';

function clearMaterialTextures() {
    if (streamSession.meshSurface) {
        for (const {image} of liveTextures.values()) {
            if (image) {
                streamSession.meshSurface.gl.deleteTexture(image);
            }
        }
    }
    liveTextures.clear();
    streamSession.residentMaterialBytes = 0;
}

function dxt1Status(entries) {
    const rows = entries.map(entry => liveTextures.get(entry.texture));
    if (rows.some(row => row.reason === "device")) {
        return "作者 DXT1：设备扩展或上传不可用，缺失贴图以纯色显示";
    }
    const levels = rows.map(row => row.levels ?? 0).join(" / ");
    if (rows.some(row => row.reason === "budget")) {
        return "作者 DXT1：预算限制（各贴图保留级数 " + levels + "）";
    }
    return "作者 DXT1：原压缩块已上传（各贴图保留级数 " + levels + "）";
}

function updateTextureStatus(meshes) {
    const dds = meshes.filter(entry => entry.texture?.dxt1);
    ddsStatus.textContent = dds.length ? dxt1Status(dds) : "";
    textureBudgetStatus.textContent = "";
    if (textureBudget.value !== "") {
        const skipped = [...liveTextures.values()].filter(row => row.reason === "budget").length;
        textureBudgetStatus.textContent = "作者贴图负载 " + streamSession.residentMaterialBytes + " / " +
            textureBudget.value + " B · 预算不足以纯色显示 " + skipped + " 件";
    }
}

function chosenTexture(texture, free) {
    const {width, height, dxt1} = texture;
    if (!dxt1) {
        const bytes = width * height * 4;
        return bytes <= free ? {first: 0, bytes, levels: 1} : null;
    }
    const sizes = dxt1.map((_, level) => mipShape(width, height, level));
    const blocks = sizes.map(([w, h]) => dxt1Bytes(w, h));
    let bytes = blocks.reduce((sum, next) => sum + next, 0);
    for (const [first, [w, h]] of sizes.entries()) {
        // Lower dimensions still work beneath an aligned level 0; a tail must start at an aligned size.
        if (w % 4 === 0 && h % 4 === 0 && bytes <= free) {
            return {first, bytes, levels: blocks.length - first};
        }
        bytes -= blocks[first];
    }
    return null;
}

function allocateMaterial(gl, texture) {
    const limit = textureBudget.value === "" ? Infinity : Number(textureBudget.value);
    const selected = chosenTexture(texture, limit - streamSession.residentMaterialBytes);
    if (!selected) {
        return {image: null, reason: "budget"};
    }
    const image = uploadAuthorTexture(gl, texture, selected.first);
    if (!image) {
        return {image: null, reason: "device"};
    }
    streamSession.residentMaterialBytes += selected.bytes;
    return {image, levels: selected.levels};
}

// Draw order owns the allocation order. Redrawing or reflecting the same mesh never reloads a texture.

function materialTexture(gl, texture) {
    if (!texture) {
        return null;
    }
    if (!liveTextures.has(texture)) {
        liveTextures.set(texture, allocateMaterial(gl, texture));
    }
    return liveTextures.get(texture).image;
}

function uploadAuthorTexture(gl, texture, first) {
    const image = gl.createTexture();
    if (!image) {
        return null;
    }
    gl.bindTexture(gl.TEXTURE_2D, image);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    if (texture.dxt1) {
        if (!uploadDxt1(gl, texture, first)) {
            gl.deleteTexture(image);
            return null;
        }
    } else {
        const rgba = textureBytes(texture.rgba);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, texture.width, texture.height,
            0, gl.RGBA, gl.UNSIGNED_BYTE, rgba);
        if (gl.getError() !== gl.NO_ERROR) {
            gl.deleteTexture(image);
            return null;
        }
    }
    return image;
}

function textureBytes(base64) {
    return Uint8Array.from(atob(base64), byte => byte.charCodeAt(0));
}

function uploadDxt1(gl, texture, first) {
    const format = gl.getExtension("WEBGL_compressed_texture_s3tc");
    if (!format) {
        return false;
    }
    const levels = texture.dxt1.slice(first);
    for (const [level, blocks] of levels.entries()) {
        const [width, height] = mipShape(texture.width, texture.height, first + level);
        gl.compressedTexImage2D(gl.TEXTURE_2D, level, format.COMPRESSED_RGB_S3TC_DXT1_EXT,
            width, height, 0, textureBytes(blocks));
        if (gl.getError() !== gl.NO_ERROR) {
            return false;
        }
    }
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, levels.length - 1);
    if (levels.length > 1) {
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST_MIPMAP_NEAREST);
    }
    return gl.getError() === gl.NO_ERROR;
}

function mipShape(width, height, level) {
    return [Math.max(1, width >> level), Math.max(1, height >> level)];
}

function dxt1Bytes(width, height) {
    return Math.ceil(width / 4) * Math.ceil(height / 4) * 8;
}

function checkedMip(blocks, width, height) {
    const size = dxt1Bytes(width, height);
    return [width, height].every(axis => axis <= 2 || axis % 4 === 0) &&
        typeof blocks === "string" && blocks.length <= Math.ceil(size / 3) * 4 &&
        atob(blocks).length === size;
}

function checkedTextureBytes(width, height, rgba, dxt1) {
    if (Array.isArray(dxt1)) {
        const count = Math.floor(Math.log2(Math.max(width, height))) + 1;
        return rgba === undefined && width % 4 === 0 && height % 4 === 0 &&
            dxt1.length >= 1 && dxt1.length <= count &&
            dxt1.every((blocks, level) => checkedMip(blocks, ...mipShape(width, height, level)));
    }
    return dxt1 === undefined && typeof rgba === "string" && rgba.length <= 21848 &&
        atob(rgba).length === width * height * 4;
}

function checkedTexture(entry) {
    if (!entry.texture) {
        return true;
    }
    const {sha256, width, height, uv, rgba, dxt1} = entry.texture;
    return /^[0-9a-f]{64}$/.test(sha256) && [width, height].every(n => Number.isInteger(n) && n >= 1 && n <= 64) &&
        uv.length === entry.vertices.length &&
        uv.every(pair => pair.length === 2 && pair.every(n => Number.isFinite(n) && n >= 0 && n <= 1)) &&
        checkedTextureBytes(width, height, rgba, dxt1);
}

function checkedMesh(entry, source) {
    const exact = source.find(row => row.index === entry.index);
    return exact && exact.position.every((v, i) => v === entry.position[i]) &&
        /^[0-9a-f]{64}$/.test(entry.sha256) && entry.vertices.length <= 1024 &&
        entry.vertices.every(v => v.length === 3 && v.every(Number.isFinite)) &&
        entry.indices.length <= 6144 && entry.indices.length % 3 === 0 &&
        entry.indices.every(i => Number.isInteger(i) && i >= 0 && i < entry.vertices.length) &&
        checkedTexture(entry);
}

export {checkedMesh, clearMaterialTextures, materialTexture, updateTextureStatus};
