# FMA 3D 경혈·해부 통합 아틀라스 (BMI 25 남성 표준 모델) 작업지침서

- **작성일**: 2026-12-01
- **대상 저장소**: `C:\workspace\acupoint_anatomy`
- **생성 스크립트**: [build_fma_3d_atlas.py](file:///C:/workspace/acupoint_anatomy/scripts/fma/build_fma_3d_atlas.py)
- **최종 산출물**: [fma-3d-acupoint-atlas-bmi25.html](file:///C:/workspace/acupoint_anatomy/tools/fma-3d-acupoint-atlas-bmi25.html)

---

## 1. 작업 목표 및 범위
`acupoint-handbook.html`에 수록된 **14경맥 361경혈 표준 정본**과 로컬 **FMA · BodyParts3D 4.0 전신 3D 해부 메쉬**, 그리고 **SMPL-X BMI 25.0 남성 체형 피부 모델**을 결합하여, 인터넷 없이 브라우저에서 즉시 열람·회전·계층 투과·경혈 탐색이 가능한 **단일 HTML 인터랙티브 3D 아틀라스**를 생성한다.

---

## 2. 원천 데이터 및 의존 리소스

| 구분 | 파일/경로 | 역할 |
|---|---|---|
| 361경혈 핸드북 정본 | `C:\workspace\acupoint_anatomy\tools\acupoint-handbook.html` | `POINTS_DATA`(361혈), `MERIDIANS`(14경맥 색상·명칭) 추출 |
| FMA 해부 매핑 DB | `C:\workspace\acupoint_anatomy\data\acupoint_fma_mapping.json` | 361혈 ↔ FMA ID 6,122건 매핑(근육·뼈·신경·혈관·장기) |
| 문헌 자입깊이 DB | `C:\workspace\acupoint_anatomy\data\자입깊이_문헌평균_추정.json` | 경혈별 문헌 평균 자침 깊이(mm) → 3D 자침 벡터 길이 |
| SMPL-X 체형 피부 | `%LOCALAPPDATA%\acupoint_fma\smplx_bodies\male_bmi24.obj`, `male_bmi30.obj` | BodyParts3D 관절 중심에 정합된 남성 피부 메쉬(10,475정점 동일 위상) |
| BodyParts3D 4.0 | `%LOCALAPPDATA%\acupoint_fma\bodyparts3d\isa_BP3D_4.0_obj_99`, `partof_BP3D_4.0_obj_99` | 전신 골격·근육·혈관·신경·장기 FMA 3D 메쉬 |
| 골도분촌 정위 엔진 | `C:\workspace\acupoint_anatomy\scripts\fma\acupoint_locate.py` | 33개 대표 경혈의 뼈 기준점 기반 정밀 피부 정위 |
| WebGL 런타임 캐시 | `%LOCALAPPDATA%\acupoint_fma\web\three-0.160.0.js`, `orbit-0.160.0.js` | HTML 내부 `data:text/javascript;base64` 오프라인 내장 |

---

## 3. 단계별 구축 파이프라인

### Step 1. BMI 25.00 남성 SMPL-X 피부 생성
- BodyParts3D 4.0 기본 피부(`FMA:7163`)는 생체 대비 피하조직 편향이 존재하므로, BodyParts3D 관절 중심에 사전 정합된 SMPL-X 남성 메쉬를 사용한다.
- `male_bmi24.obj` (`BMI 23.91`, `70.89 kg`, `1.7218 m`)와 `male_bmi30.obj` (`BMI 29.87`, `88.58 kg`, `1.7220 m`)는 동일한 10,475정점 위상을 공유한다.
- 선형 보간 계수 $t = \frac{25.00 - 23.91}{29.87 - 23.91} \approx 0.1829$를 적용해 **BMI 25.00, 신장 1.722 m, 체중 약 74.1 kg**의 남성 체형 `betas`를 산출한다.
- **아래팔·손바닥 해부학적 회외(Supination) 보정**: SMPL-X 기본 관절 정합 자세는 아래팔이 회내(pronated, 손바닥이 뒤쪽 `+Y`, 엄지가 안쪽)되어 BodyParts3D 4.0 골격(노뼈 가쪽·자뼈 안쪽, 손바닥 전면 `-Y`)과 180° 반대로 놓이는 오류가 있다. 이를 해결하기 위해 `SMPLX_MALE.npz` LBS 단계에서 어깨 축회전(15%)·팔꿈치(45%)·손목(40%)에 회외 회전(좌 `-165°`, 우 `-180°`)을 분산 적용해 손바닥 법선이 전면(`-Y`), 엄지가 가쪽(노뼈 측)을 향하도록 정렬한다.

### Step 2. 전신 FMA 해부 계층 로드 및 경량화
- BodyParts3D 원본 전신 메쉬는 수십만 면에 달해 웹 브라우저에서 직접 렌더링하기 무겁다.
- `open3d.geometry.TriangleMesh.simplify_vertex_clustering`을 계층별 보셀 크기(4.0~8.5 mm)로 적용해 해부학적 윤곽을 유지하면서 경량화하고, Float32 정점 + Uint32 인덱스를 base64로 압축 내장한다.
- 포함 계층(총 17개):
  1. **체표 피부**: SMPL-X BMI 25 남성 (원본 10,475정점 무손실 유지, 기본 투명도 34%)
  2. **골격계**: 축성 골격(`FMA:23881`) + 사지 뼈(`FMA:13303, 23463, 23466, 9611, 24476, 24479`)
  3. **근육계**: 전신 근육(`FMA:72954`, 기본 OFF/토글 가능)
  4. **혈관계**: 동맥계(`FMA:50720`) · 정맥계(`FMA:50722`)
  5. **신경계**: 전신 신경계(`FMA:7157`)
  6. **주요 장기**: 뇌(`50801`), 심장(`7088`), 폐(`7309/7310`), 간(`7197`), 위(`7148`), 신장(`15624/15625`), 비장(`7196`), 소장·대장(`7200/7201`), 횡격막(`13295`), 기관(`7394`)

### Step 3. 14경맥 361경혈 3D 좌표 정위 및 출처 등급화 (B1 규범 참고)
- **Tier A — 골도분촌 정위 (33혈)**: `acupoint_locate.py`의 `loc_*` 함수로 산출된 뼈 기준점 피부 좌표를 BMI 25 남성 피부 최근접 정점에 투영한다.
- **Tier B — FMA 구조 중심점 투영 (328혈)**: `acupoint_fma_mapping.json`에 매핑된 해당 경혈의 해부구조(근육·뼈 가중치 1.5, 신경·혈관 1.0) 중심점을 계산하고 이상치를 제거한 뒤, 각 경맥의 해부학적 체표 방향(전면/후면/외측/정중선)으로 BMI 25 남성 피부 표면에 투영한다. 매핑 메쉬가 없는 혈위는 동일 경맥 인접 정위 경혈 사이를 선형 보간해 피부에 투영한다.
- **자침 깊이 벡터**: 각 경혈 피부 정점의 내향 법선 벡터(`-vertex_normal`) 방향으로 문헌 평균 자입깊이(`depth_mm`)만큼 3D 바늘 경로를 시각화한다.
- **학술 표기 준수**: 모든 3D 좌표는 규범 해부 형상 참고(**B1 보조**)이며 생체 실측(B2)이나 안전 깊이 확정치가 아님을 UI 배지와 푸터에 명시한다.

### Step 4. 인터랙티브 웹 아틀라스 UI 구성
- **좌측 패널**: 361혈 실시간 검색(코드·한글·한자·이명·적응증·KCD), 14경맥 색상 필터, 정위 등급 배지(`골도정위`/`FMA투영`)
- **중앙 3D 스테이지**: Three.js WebGL 60 FPS, 8개 카메라 프리셋(`정면·후면·우측면·좌측면·두경부·체간·상지·하지`), 경맥선/경혈점/자침깊이 벡터 토글, 3D 구 클릭 레이캐스팅
- **우측 패널**: 17개 FMA 해부 계층별 체크박스·불투명도 슬라이더 + 선택 경혈의 전체 핸드북 카드(취혈, FMA 해부구조 배지, 교재 근육·신경·혈관, 문헌별 자침깊이·황룡상 고증, KCD 적응증, 주의사항/이명 혼동 경보)

---

## 4. 실행 및 검증 절차

```powershell
# 1. 아틀라스 빌드 실행
cd C:\workspace\acupoint_anatomy
python -X utf8 scripts\fma\build_fma_3d_atlas.py

# 2. 산출물 확인 (파일 크기·361혈·17계층 무결성)
Get-Item tools\fma-3d-acupoint-atlas-bmi25.html | Select-Object Name, Length, LastWriteTime

# 3. (선택) Google Drive 배포 동기화 (--prune 금지)
python C:\workspace\acupoint_anatomy\scripts\deploy_workspace_outputs.py
```

---

## 5. 출처 및 라이선스 표기 (필수 유지)
- **체표 모델**: SMPL-X (Pavlakos et al., CVPR 2019), © Max Planck Institute for Intelligent Systems, SMPL-X Body License (CC BY 4.0)
- **3D 해부 구조**: BodyParts3D 4.0, © The Database Center for Life Science (DBCLS), CC BY-SA 2.1 JP / Foundational Model of Anatomy (FMA)
- **경혈 데이터**: 원광대학교 한의과대학 경혈학 핸드북 정본 (14경맥 361경혈)
