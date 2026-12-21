// 【模块职责】驱动地图的本地气候、光照和时间进度。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {authoredWeather, percent} from '/zenith-authored-weather.js';
import {daylight, photometry} from '/zenith-daylight.js';
import {climateStatus, climateSwitch, streamSession} from '/zenith-stream-session.js';

function bindClimate(target, atmosphere) {
    const {gl, climate, sky, weather, illuminance} = target;
    gl.uniform1i(climate, Number(atmosphere !== null));
    if (atmosphere !== null) {
        gl.uniform3fv(sky, atmosphere.tint);
        gl.uniform3f(weather, atmosphere.rain, atmosphere.mist, atmosphere.wetness);
        gl.uniform1f(illuminance, Math.min(1, atmosphere.lux / 28000));
    }
}

function pauseClimate() {
    cancelAnimationFrame(streamSession.climateFrame);
    streamSession.climateFrame = 0;
    streamSession.climateStep = null;
}

function stopClimate() {
    pauseClimate();
    streamSession.climateElapsed = 0;
    streamSession.climateMinute = -1;
    climateStatus.textContent = "";
}

function atmosphere() {
    if (!climateSwitch.checked) {
        return null;
    }
    const cloud = authoredWeather(streamSession.climateElapsed);
    const minute = Math.floor(290 + 30 * streamSession.climateElapsed) % 1440;
    const sampleMinute = minute - minute % 15;
    if (streamSession.climateMinute !== sampleMinute) {
        streamSession.climateMinute = sampleMinute;
        streamSession.climateLux = photometry(sampleMinute).diffuseLux;
    }
    climateStatus.textContent = "降雨 " + percent(cloud.rain) + " · 雾 " + percent(cloud.mist)
        + " · 湿润 " + percent(cloud.wetness) + " · 模型照度 " + Math.round(streamSession.climateLux) + " lx";
    return {...cloud, tint: daylight(minute).fog, lux: streamSession.climateLux};
}

function resumeClimate() {
    if (!streamSession.climateFrame && climateSwitch.checked && !document.hidden) {
        streamSession.climateFrame = requestAnimationFrame(animateClimate);
    }
}

function animateClimate(now) {
    streamSession.climateFrame = 0;
    const delta = (now - (streamSession.climateStep ?? now)) * .001;
    if (streamSession.climateStep === null || delta >= 1 / 15) {
        streamSession.climateElapsed += Math.min(.2, delta);
        streamSession.climateStep = now;
        streamSession.redrawMeshes?.();
    }
    resumeClimate();
}

export {atmosphere, bindClimate, pauseClimate, resumeClimate, stopClimate};
