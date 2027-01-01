import { useEffect, useRef, useState } from "react";
import { Layers, Minus, Plus, RotateCw } from "lucide-react";
import { useGeo, useMeta } from "../api";
import { Link } from "../router";
import { count } from "../format";
import type { Cluster, MapFeature } from "../types";

type LatLng = { lat(): number; lng(): number };
type MapHandle = {
  setCenter(position: LatLng): void;
  getCenter(): LatLng;
  destroy(): void;
};
type MarkerHandle = { setMap(map: MapHandle | null): void };
type MapSDK = {
  Map: new (
    element: HTMLElement,
    options: Record<string, unknown>,
  ) => MapHandle;
  LatLng: new (lat: number, lng: number) => LatLng;
  Marker: new (options: Record<string, unknown>) => MarkerHandle;
  Point: new (x: number, y: number) => unknown;
  Position: Record<string, unknown>;
};
declare global {
  interface Window {
    naver?: { maps: MapSDK };
    navermap_authFailure?: () => void;
  }
}
let sdkPromise: Promise<MapSDK> | null = null;
function loadSDK(clientId: string) {
  if (window.naver?.maps) return Promise.resolve(window.naver.maps);
  if (sdkPromise) return sdkPromise;
  sdkPromise = new Promise<MapSDK>((resolve, reject) => {
    const script = document.createElement("script");
    const timeout = window.setTimeout(
      () => reject(new Error("네이버 지도 응답 지연")),
      12000,
    );
    window.navermap_authFailure = () =>
      window.dispatchEvent(new Event("naver-map-failed"));
    script.src =
      "https://oapi.map.naver.com/openapi/v3/maps.js?ncpKeyId=" +
      encodeURIComponent(clientId);
    script.async = true;
    script.onload = () => {
      clearTimeout(timeout);
      if (window.naver?.maps) resolve(window.naver.maps);
      else reject(new Error("지도 SDK를 읽지 못했습니다."));
    };
    script.onerror = () => {
      clearTimeout(timeout);
      reject(new Error("지도 연결 실패"));
    };
    document.head.appendChild(script);
  });
  return sdkPromise;
}

// 수도권·충청·영남처럼 면적이 좁고 인접한 시·도의 SVG 라벨이 서로 겹치지 않도록 중심 좌표를 보정한다.
const NATIONAL_LABEL_OFFSET: Record<string, [number, number]> = {
  서울: [0, 3],
  인천: [-34, 8],
  경기: [20, 22],
  세종: [-12, -16],
  충남: [-18, 12],
  충북: [16, -6],
  대전: [4, 14],
  경북: [4, -10],
  대구: [0, 8],
  울산: [16, -6],
  부산: [14, 10],
  경남: [-8, 6],
};

function regionLabel(f: MapFeature, dense: boolean) {
  if (f.sgg) {
    const base = f.sgg.replace(/구$/, "");
    if (!dense) return base;
    // 경기처럼 시·구가 촘촘한 확대 지도에서는 '성남시분당' 대신 '분당', '파주시' 대신 '파주'로 줄여 겹침을 줄인다.
    if (base.includes("시") && !base.endsWith("시")) {
      return base.replace(/^.+시/, "");
    }
    return base.replace(/[시군]$/, "");
  }
  return f.short || f.name.replace(/서울\s*/, "");
}

export function RegionMap({
  features,
  selected,
  onSelect,
  viewBox = "0 0 1000 820.9",
  dark = false,
  autoFit = false,
}: {
  features: MapFeature[];
  selected?: string;
  onSelect?: (feature: MapFeature) => void;
  viewBox?: string;
  dark?: boolean;
  autoFit?: boolean;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const [fit, setFit] = useState<{
    viewBox: string;
    fontSize: number;
    visibleCodes: Set<string>;
  } | null>(null);
  const isNational = !autoFit && features.some((f) => f.short === "서울");
  const dense = autoFit && features.length > 20;
  useEffect(() => {
    if (!autoFit || !svg.current || !features.length) {
      setFit(null);
      return;
    }
    const boxes = Array.from(svg.current.querySelectorAll("path")).map((p) =>
      p.getBBox(),
    );
    const x = Math.min(...boxes.map((b) => b.x)),
      y = Math.min(...boxes.map((b) => b.y));
    const right = Math.max(...boxes.map((b) => b.x + b.width)),
      bottom = Math.max(...boxes.map((b) => b.y + b.height));
    const width = Math.max(right - x, 1);
    const height = Math.max(bottom - y, 1);
    // 축소된 viewBox 크기에 비례해 여백과 라벨 글자 크기를 맞추고, 밀집 권역에서 겹치는 작은 라벨은 숨긴다.
    const pad = Math.max(width, height) * 0.12;
    const vbW = width + pad * 2;
    const vbH = height + pad * 2;
    const ratio =
      features.length > 30
        ? 0.022
        : features.length > 15
          ? 0.027
          : features.length > 5
            ? 0.034
            : 0.042;
    const fontSize = Math.min(vbW, vbH) * ratio;
    const order = features
      .map((f, i) => ({
        f,
        area: (boxes[i]?.width || 0) * (boxes[i]?.height || 0),
        isSelected: selected === f.name || selected === f.short,
      }))
      .sort((a, b) =>
        a.isSelected !== b.isSelected
          ? a.isSelected
            ? -1
            : 1
          : b.area - a.area,
      );
    const placed: { l: number; r: number; t: number; b: number }[] = [];
    const visibleCodes = new Set<string>();
    const gap = fontSize * 0.2;
    for (const item of order) {
      const label = regionLabel(item.f, dense);
      const halfW = (label.length * fontSize * 1.1) / 2;
      const halfH = (fontSize * 1.3) / 2;
      const box = {
        l: item.f.cx - halfW,
        r: item.f.cx + halfW,
        t: item.f.cy - halfH,
        b: item.f.cy + halfH,
      };
      const overlaps = placed.some(
        (p) =>
          box.l < p.r + gap &&
          box.r + gap > p.l &&
          box.t < p.b + gap &&
          box.b + gap > p.t,
      );
      if (item.isSelected || !overlaps) {
        placed.push(box);
        visibleCodes.add(item.f.code);
      }
    }
    setFit({
      viewBox: `${x - pad} ${y - pad} ${vbW} ${vbH}`,
      fontSize,
      visibleCodes,
    });
  }, [autoFit, features, selected, dense]);
  const interactive = Boolean(onSelect);
  return (
    <svg
      ref={svg}
      className={
        "region-map" +
        (dark ? " dark-map" : "") +
        (autoFit ? " fit-map" : "") +
        (isNational ? " national-map" : "") +
        (interactive ? " is-interactive" : "")
      }
      viewBox={autoFit && fit ? fit.viewBox : viewBox}
      role={interactive ? "group" : "img"}
      aria-label="행정구역 지도"
    >
      {/* 모든 행정구역 폴리곤을 먼저 그린 뒤 라벨 레이어를 뒤에 두어 서울·세종 등 좁은 지역 글자가 인접 시·도에 가리지 않게 한다. */}
      <g className="map-polygons">
        {features.map((f) => {
          const isSelected = selected === f.name || selected === f.short;
          return (
            <g
              key={f.code}
              role={interactive ? "button" : undefined}
              tabIndex={interactive ? 0 : undefined}
              aria-label={interactive ? f.name : undefined}
              onClick={interactive ? () => onSelect?.(f) : undefined}
              onKeyDown={
                interactive
                  ? (e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelect?.(f);
                      }
                    }
                  : undefined
              }
              className={
                isSelected ? "map-region selected-region" : "map-region"
              }
            >
              {interactive && <title>{f.name}</title>}
              <path d={f.d} />
            </g>
          );
        })}
      </g>
      {(!autoFit || fit) && (
        <g
          className="map-labels"
          aria-hidden="true"
          style={autoFit && fit ? { fontSize: fit.fontSize } : undefined}
        >
          {features.map((f) => {
            if (autoFit && fit && !fit.visibleCodes.has(f.code)) return null;
            const isSelected = selected === f.name || selected === f.short;
            const label = regionLabel(f, dense);
            const [dx, dy] = isNational
              ? NATIONAL_LABEL_OFFSET[label] || [0, 0]
              : [0, 0];
            return (
              <text
                key={f.code}
                className={
                  isSelected ? "map-label selected-label" : "map-label"
                }
                x={f.cx + dx}
                y={f.cy + dy}
                textAnchor="middle"
              >
                {label}
              </text>
            );
          })}
        </g>
      )}
    </svg>
  );
}

export function PlaceMap({
  clusters = [],
  region,
  onRegion,
  onRefresh,
  compact = false,
}: {
  clusters?: Cluster[];
  region: string;
  onRegion?: (region: string) => void;
  onRefresh?: () => void;
  compact?: boolean;
}) {
  const geo = useGeo();
  const meta = useMeta();
  const surface = useRef<HTMLDivElement>(null);
  const map = useRef<MapHandle | null>(null);
  const [sdk, setSDK] = useState<MapSDK>();
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(1);
  const features = geo?.seoul || [];
  const canUseSDK = features.some(
    (f) => f.lat !== undefined && f.lng !== undefined,
  );
  const live = Boolean(sdk && !failed && canUseSDK);
  useEffect(() => {
    if (!meta.naverMapsClientId) return;
    let active = true;
    loadSDK(meta.naverMapsClientId)
      .then((s) => {
        if (active) setSDK(s);
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    const error = () => setFailed(true);
    window.addEventListener("naver-map-failed", error);
    return () => {
      active = false;
      window.removeEventListener("naver-map-failed", error);
    };
  }, [meta.naverMapsClientId]);
  useEffect(() => {
    if (!sdk || !surface.current || !canUseSDK || failed) return;
    const f =
      features.find((f) => f.name === region) ||
      features.find((f) => f.name === "서울 영등포구") ||
      features[0];
    map.current = new sdk.Map(surface.current, {
      center: new sdk.LatLng(f.lat!, f.lng!),
      zoom: compact ? 11 : 10,
      zoomControl: !compact,
      mapTypeControl: !compact,
      scaleControl: !compact,
      mapDataControl: true,
      scrollWheel: !compact,
      draggable: !compact,
      zoomControlOptions: { position: sdk.Position.TOP_RIGHT },
    });
    return () => {
      map.current?.destroy();
      map.current = null;
    };
  }, [sdk, canUseSDK, failed]);
  useEffect(() => {
    if (!sdk || !map.current || !live) return;
    const markers: MarkerHandle[] = [];
    const list = clusters.length
      ? clusters.filter((c) => c.region.startsWith("서울 "))
      : [{ region, venues: 0 }];
    for (const c of list) {
      const f = features.find((f) => f.name === c.region);
      if (!f || f.lat === undefined || f.lng === undefined) continue;
      const label =
        c.region.replace("서울 ", "") +
        (clusters.length ? " " + count(c.venues) : "");
      let node: HTMLElement;
      if (onRegion) {
        const button = document.createElement("button");
        button.type = "button";
        button.className =
          "map-cluster" + (c.region === region ? " active" : "");
        button.textContent = label;
        button.setAttribute(
          "aria-label",
          c.region + (clusters.length ? " " + c.venues + "곳" : " 지역 위치"),
        );
        button.onclick = () => onRegion(c.region);
        node = button;
      } else {
        const badge = document.createElement("div");
        badge.className =
          "map-cluster readonly" + (c.region === region ? " active" : "");
        badge.textContent = label;
        badge.setAttribute("aria-label", c.region + " 지역 위치");
        node = badge;
      }
      markers.push(
        new sdk.Marker({
          map: map.current,
          position: new sdk.LatLng(f.lat, f.lng),
          icon: { content: node, anchor: new sdk.Point(30, 12) },
        }),
      );
    }
    const f = features.find((f) => f.name === region);
    if (f?.lat !== undefined && f?.lng !== undefined)
      map.current.setCenter(new sdk.LatLng(f.lat, f.lng));
    return () => markers.forEach((marker) => marker.setMap(null));
  }, [sdk, live, clusters, region, features, onRegion]);
  const search = () => {
    if (live && map.current) {
      const center = map.current.getCenter();
      const nearest = features
        .filter((f) => f.lat !== undefined && f.lng !== undefined)
        .sort(
          (a, b) =>
            (a.lat! - center.lat()) ** 2 +
            (a.lng! - center.lng()) ** 2 -
            ((b.lat! - center.lat()) ** 2 + (b.lng! - center.lng()) ** 2),
        )[0];
      if (nearest) onRegion?.(nearest.name);
    }
    onRefresh?.();
  };
  // 모바일 지도 하단의 재검색 버튼과 클러스터 배지가 겹치지 않도록 상위 4개 구만 표시한다.
  const shown = [...clusters]
    .filter((c) => c.region.startsWith("서울 "))
    .sort((a, b) => b.payments - a.payments)
    .slice(0, compact ? 0 : 4);
  const selected = clusters.find((c) => c.region === region);
  if (!compact && selected && !shown.some((c) => c.region === region))
    shown.push(selected);
  return (
    <div className={"place-map-wrap" + (compact ? " compact-map" : "")}>
      <div className="map-canvas" ref={surface} hidden={!live} />
      {!live && (
        <div className="fallback-map">
          <div
            className="fallback-map-layer"
            style={{ transform: `scale(${zoom})` }}
          >
            <RegionMap
              features={features}
              selected={region}
              onSelect={onRegion ? (f) => onRegion(f.name) : undefined}
              viewBox={geo?.projection.seoul.viewBox}
            />
            {shown.map((c) => {
              const f = features.find((f) => f.name === c.region);
              return f ? (
                <button
                  className={
                    "map-cluster positioned" +
                    (c.region === region ? " active" : "")
                  }
                  key={c.region}
                  style={{
                    left: f.cx / 10 + "%",
                    top: (f.cy / 820.9) * 100 + "%",
                  }}
                  onClick={() => onRegion?.(c.region)}
                >
                  {c.region.replace("서울 ", "")} {count(c.venues)}
                </button>
              ) : null;
            })}
          </div>
        </div>
      )}
      <div className="map-current-region">{region || "서울 전체"}</div>
      {!compact && (
        <button
          type="button"
          className="map-search"
          onClick={search}
          title="지도 중심에서 가까운 구의 기록을 확인합니다"
        >
          <RotateCw size={14} />이 지역 다시 검색
        </button>
      )}
      {!live && !compact && (
        <div className="map-zoom">
          <button
            aria-label="지도 확대"
            onClick={() => setZoom((v) => Math.min(2.2, v + 0.3))}
          >
            <Plus size={18} />
          </button>
          <button
            aria-label="지도 축소"
            onClick={() => setZoom((v) => Math.max(1, v - 0.3))}
          >
            <Minus size={18} />
          </button>
        </div>
      )}
      {!live && (
        <Link className="fallback-attribution" href="/sources?tab=sources">
          행정경계 지도 · SGIS / admdongkor
        </Link>
      )}
      {!live && !compact && (
        <span className="map-provider-state">
          <Layers size={12} />
          {failed
            ? "지도 연결 지연 · 지역 경계 표시"
            : "지역 경계 · 가게 좌표 미확인"}
        </span>
      )}
    </div>
  );
}
