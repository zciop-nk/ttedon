/** 장터 내 위치 반경 검색(F06-03) 도우미 — 화면과 테스트가 같은 문구·규칙을 쓴다. */
export type GeoRadius = { lat: number; lng: number; radiusKm: number };

export const RADIUS_OPTIONS_KM = [1, 3, 5, 10] as const;
export const DEFAULT_RADIUS_KM = 5;
export const MAX_RADIUS_KM = 50;

/** 하버사인 거리(km, 소수 첫째 자리로 온 값)를 화면 문구로. 값이 없거나 이상하면 null. */
export function formatDistanceKm(km: number | null | undefined): string | null {
  if (km === null || km === undefined || !Number.isFinite(km) || km < 0) return null;
  if (km < 0.1) return "약 100m 안쪽";
  if (km < 1) return `약 ${Math.max(100, Math.round((km * 1000) / 100) * 100)}m`;
  return `약 ${km.toFixed(1)}km`;
}

/** 브라우저 위치 오류 코드(GeolocationPositionError.code)를 사용자 문구로. */
export function geoErrorMessage(code: number | null | undefined, instead = "지역으로 찾아 주세요."): string {
  if (code === 1) return `위치 권한을 허용하지 않으셨어요. 브라우저 설정에서 허용하거나, ${instead}`;
  if (code === 2) return `지금은 위치를 찾을 수 없어요. 잠시 뒤 다시 시도하거나, ${instead}`;
  if (code === 3) return `위치를 확인하는 데 시간이 오래 걸려요. 다시 시도하거나, ${instead}`;
  return `위치를 확인하지 못했어요. ${instead}`;
}

export function isValidRadius(km: number): boolean {
  return Number.isFinite(km) && km > 0 && km <= MAX_RADIUS_KM;
}

/** 반경 검색 쿼리로 바꾼다. 잘못된 위치·반경이면 null(서버로 보내지 않는다). */
export function toGeoQuery(geo: GeoRadius | null): { lat: number; lng: number; radiusKm: number } | null {
  if (!geo) return null;
  const { lat, lng, radiusKm } = geo;
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  if (lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  if (!isValidRadius(radiusKm)) return null;
  return { lat: Number(lat.toFixed(4)), lng: Number(lng.toFixed(4)), radiusKm };
}
