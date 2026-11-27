export const ROUTES = [
  { path: '/', expected_status: 200, name: '자료관 홈', color: '#9c91fa' },
  { path: '/health', expected_status: 200, name: '서비스 상태', color: '#69ddd0' },
  { path: '/staff', expected_status: 403, name: '직원 전용', color: '#75bbf8' },
  { path: '/missing', expected_status: 404, name: '없는 페이지', color: '#f4b872' },
];

export const FLOW = [
  { key: 'probe', name: '점검기', color: '#75bbf8' },
  { key: 'site', name: '가상 사이트', color: '#9c91fa' },
  { key: 'store', name: '관찰 기록', color: '#69ddd0' },
];
