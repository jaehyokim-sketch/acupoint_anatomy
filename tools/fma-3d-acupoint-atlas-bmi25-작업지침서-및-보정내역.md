# FMA 3D 해부 아틀라스 (`fma-3d-acupoint-atlas-bmi25.html`) 작업지침서 및 Refine 보정 내역서

- **대상 파일**: `C:\workspace\acupoint_anatomy\tools\fma-3d-acupoint-atlas-bmi25.html` (`38.64 MB`, 총 `42`개 해부 레이어, 순수 해부 아틀라스 `acupoint refs=False`)
- **핵심 빌더**: `C:\workspace\acupoint_anatomy\scripts\fma\build_fma_3d_atlas.py`
- **패치 파이프라인**: `patch_scalp_fma_layers.py` (스크래치) + `C:\workspace\acupoint_anatomy\data\fma_3d_custom\`
- **신경 명세 데이터**: `C:\workspace\acupoint_anatomy\data\fma_3d_custom\excel_nerve_specs.json` (원본: `C:\workspace\acupoint_anatomy\data\신경 명칭.xlsx`)
- **최종 갱신일**: 2026-12-03

---

## Part 1. 작업지침서 (Standard Operating Procedure)

### 1.1 좌표계 및 자세 기준
1. **BodyParts3D (BP3D) 작업 좌표계**:
   - `X`: 좌(+)/우(-) 방향 (단위: `mm`, 해부학적 우측이 `X < 0`)
   - `Y`: 후(+)/전(-) 방향 (단위: `mm`, 전방/안면 방향이 `Y < 0`)
   - `Z`: 하(-)/상(+) 방향 (단위: `mm`, 두정부 방향이 `+Z`)
2. **Three.js 뷰어 변환 (`to_view`)**:
   - HTML 내부의 `pos` (`<f4`, Float32 Base64) 및 `idx` (`<u4`, Uint32 Base64)는 아래 변환으로 인코딩한다.
   - `center = [1.5876, 780.0139, 103.0002]`
   - `view_xyz = [bp_x, bp_z, -bp_y] - center`
   - 역변환(HTML → BP3D): `vv = pos_f32 + center`, `bp_xyz = [vv_x, -vv_z, vv_y]`
3. **자세 정합 원칙**:
   - 상지 외전(`abduct_arm_vertices`, `ABDUCT_DEG`): 우측(`X < 0`) `+deg`, 좌측(`X >= 0`) `-deg`
   - 우측 하지 자세(`pose_right_leg_soft`): 대칭 미러링(`_mx`)으로 생성한 우측 하지 구조물은 **튜브 메쉬화 이전의 스플라인 중심선 단계**에서 `pose_right_leg_soft(pts_b, kin)`를 1회만 적용한 뒤 골격·피부 보정을 수행한다(메쉬 생성 후 중복 적용 금지).
   - **순수 해부 아틀라스 원칙**: `fma-3d-acupoint-atlas-bmi25.html`에는 경혈(acupoint) 참조 데이터나 마커를 포함하지 않는다(`acupoint refs=False`).

### 1.2 3D 구조물 생성 및 Refine 표준 절차
1. **원시 데이터 / FMA 메쉬 확인**:
   - `mesh3d.py` (`M.load_mesh(fma_id)`) 또는 `data/fma_3d_custom/` 커스텀 `.obj`/`.json`에서 기준 골격·장기·혈관 메쉬를 로드한다.
2. **스플라인 중심선 생성 및 보정 (삼각형 왜곡 방지)**:
   - 혈관·신경 등 관형 구조물은 정점(vertex) 단위 후처리 클램핑 대신, `_catmull_rom_centripetal(..., ds=4.0)`로 리샘플링한 **중심선(spine) 단계**에서 골격 이격·안구 회피·피부 내측 클램핑·스무딩을 먼저 수행한 뒤 `make_catmull_rom_tube(...)`로 관형 메쉬를 생성한다.
   - 단, 장기 내부 말단 혈관 정리처럼 기저 메쉬의 돌출 삼각형만 제거해야 하는 경우(`trim_protruding_renal_artery_faces`)는 정점 좌표를 변형하지 않고 삼각형 단위 제거(`drop`)를 사용한다.
3. **고속 `cKDTree` 기반 골격·피부 이격 보정 (`refine_nerve_spine`)**:
   - 비워터타이트(`skeleton_axial`, `skin_bmi20`) 및 워터타이트 사지골 메쉬에 대해 `trimesh.contains()` 반복 호출 대신 `cKDTree` 최근접 정점 + 단위 외향 법선 내적(`sd = dot(p - bv, bn)`)을 사용한다.
   - 심부 체강/두개강 신경이 외측으로 밀리지 않도록 거리 가드(`skeleton_axial`: `12.0 mm`, 사지골: `28.0 mm`)를 적용한다.
   - 얇은 연부조직 구간(두피·경골 전면·수지·족지)에서는 피부 내측 클램핑 후 골격 이격 보정을 최종 적용하여 골격 관통을 최우선으로 방지한다.
4. **접합부 연속성 및 정량/시각 검증**:
   - 신규·수정 혈관은 모혈관(junction)과의 최근접 거리 `min_dist <= 0.6 mm` (이상적 `0.00 mm`)를 확인한다.
   - 골격 관통률(`inside_bone`), 피부 돌출률(`out_skin`)을 전수 정량 측정하고, `Agg` 백엔드 다각도 `Poly3DCollection` 렌더링으로 육안 검증을 수행한다.
   - 수정 후 반드시 `python -m py_compile C:\workspace\acupoint_anatomy\scripts\fma\build_fma_3d_atlas.py`를 통과시킨다.

### 1.3 Claude API 연동 지침 (`AnthropicClaudeClient`)
- 경로: `C:\workspace\anthropic-claude-integration\claude_client.py` (`.venv\Scripts\python.exe` 사용)
- 대량 해부 좌표 생성/정규화 시 타임아웃 방지를 위해 `model="claude-opus-5-5"`, `effort="low"` 및 영역별 병렬 호출(`ThreadPoolExecutor`)을 사용하고, 실측된 BP3D 골격·혈관 랜드마크 좌표를 프롬프트에 명시적으로 제공하여 해부학적 정확도를 확보한다.

---

## Part 2. 현재 레이어 구성 (`layers=42`)

| # | Layer ID | Group | FMA / 출처 | Vertices | Faces | 설명 |
|---:|---|---|---|---:|---:|---|
| 1 | `skin_bmi20` | `skin` | `SMPL-X / FMA:7163` | 10,475 | 20,908 | 체표 피부 (BMI 20 · 어깨벌림 28° · 우측 하지 20°) |
| 2 | `skeleton_axial` | `skeleton` | `FMA:23881, 13394, 13321` | 43,703 | 89,992 | 축성 골격 (두개·척주·흉곽·골반·견갑·쇄골) |
| 3 | `teeth` | `skeleton` | `FMA:12516` | 20,097 | 39,744 | 치아 (상악·하악 영구치 28치) |
| 4 | `cartilage` | `skeleton` | `FMA:59502, 52781, 55108, 55130, 7591, 67396` | 29,557 | 52,038 | 연골계 (비·이개·후두·늑연골 1~10·늑골궁·추간판) |
| 5 | `skeleton_upper` | `skeleton` | `FMA:13303, 23463, 23466` | 4,012 | 8,000 | 상지 긴뼈 (위팔뼈·노뼈·자뼈) |
| 6 | `skeleton_hand` | `skeleton` | `FMA:23889, 9612, 23914` | 8,108 | 16,000 | 손 골격 |
| 7 | `skeleton_lower` | `skeleton` | `FMA:9611, 24476, 24479, 24485` | 5,016 | 10,000 | 하지 긴뼈 (넙다리·정강·종아리·무릎뼈) |
| 8 | `skeleton_foot` | `skeleton` | `FMA:24491, 24492, 24493` | 10,104 | 20,000 | 발 골격 |
| 9 | `muscle_trunk` | `muscle` | `FMA:9616, 9617, 9619, 9620, 22594, 19086` | 20,593 | 86,161 | 두경부·체간 근육 |
| 10 | `muscle_upper` | `muscle` | `FMA:9621` | 12,450 | 42,668 | 상지 근육 |
| 11 | `muscle_lower` | `muscle` | `FMA:9622` | 15,484 | 44,336 | 하지 근육 |
| 12 | `artery` | `vessel` | `FMA:50720, 45623, 3734` | 71,143 | 144,718 | 동맥계 (전신 기반 + 두경부·체간 보정) |
| 13 | `vein` | `vessel` | `FMA:50723, 45626, 4720, 10951` | 73,242 | 149,910 | 정맥계 (전신 기반 + 두경부·체간 보정) |
| 14~19 | 두피 혈관 6종 | `vessel` | `FMA:49586/50802/49650/50932/49624/50851` | 22,268 | 44,384 | 후두·천측두·뒤귓바퀴 동·정맥 |
| 20~27 | 국소 추가 혈관 8종 | `vessel` | `FMA:10663/14319/66320/71213/71216/18868/18908/84256` | 18,328 | 36,456 | 견갑상·흉배·후상완회선V·상둔·하행슬V |
| 28 | `nerve` | `nerve` | `FMA:7157` | 9,267 | 33,747 | 신경계 (기존 FMA 기반) |
| 29 | `nerve_head_neck` | `nerve` | `FMA:7157 (Claude API Refined)` | 52,900 | 105,488 | 두경부 신경 (39종) |
| 30 | `nerve_trunk` | `nerve` | `FMA:7157 (Claude API Refined)` | 96,256 | 192,144 | 체간·척추·회음 신경 (46종) |
| 31 | `nerve_upper` | `nerve` | `FMA:7157 (Claude API Refined)` | 91,568 | 182,848 | 상지 신경 (36종) |
| 32 | `nerve_lower` | `nerve` | `FMA:7157 (Claude API Refined)` | 129,652 | 259,024 | 하지 신경 (35종) |
| 33~42 | 장기 10종 | `organ` | `FMA:50801, 7088, 7309/7310, 7197, 7148, 7196, 7203, 7200/7201, 13295, 7394` | 37,499 | 109,954 | 뇌·심장·폐·간·위·비장·신장·장·횡격막·기관 |

---

## Part 3. Refine 보정 작업 내역

### 3.1 골격·연골·치아 및 장기 보강
1. **치아 (`teeth`, `FMA:12516`)**: 영구치 28치(`39,744` faces) 추가.
2. **연골계 (`cartilage`)**: 6개 FMA 연골군에 **제8~10늑연골(false costal cartilages)** 및 제7늑연골 하연과 연결되는 **늑골궁(costal margin)** 양측을 `build_false_costal_cartilages()`로 생성하여 총 `61`개 요소, `52,038` faces 통합.
3. **신장 (`kidneys`, `FMA:7203`)**: 좌·우 신장(`FMA:7204/7205`, `5,292` faces) 레이어 추가.

### 3.2 두경부·안면 혈관 정합 보정
1. **도르래위 동·정맥 (`supratrochlear A/V`)**: 전두골 표면을 관통하지 않도록 외측 이격 보정 (`0.0%` 골격 차폐).
2. **안와 내측 눈꺼풀 동·정맥 (`inferior/superior medial palpebral A/V`)**: 안와 내 폐쇄 원형 문합 완성 (`0.00 mm` 접합, 안구 충돌 `0`건).
3. **얼굴동맥 (`facial A`) & 하악후정맥 전지 (`retromandibular V anterior division`)**: 하악지 후방 경유 및 하악골 하연 고리(hook) 경로로 보정 (`0/926` 및 `0/222` 하악골 내부 침범, 최소 이격 `5.04 mm`).

### 3.3 체간·사지 혈관 추가 및 돌출 보정
1. **고유간동맥 우지 (`proper hepatic A right branch`, `FMA:70439`)**: 우측 제12늑골(`FMA:8515`) 뒤쪽으로 돌출된 `42`개 정점을 간 내부 전방(`Y <= -80.03 mm`)으로 클램핑(`clamp_right_hepatic_behind_rib12`).
2. **신동맥 (`renal A`, `FMA:70484`)**: 신장(`FMA:7204/7205`) 및 제12늑골 바깥쪽으로 돌출된 말단 `727`개 삼각형을 정점 변형 없이 제거(`trim_protruding_renal_artery_faces`).
3. **견갑상 동·정맥 (`suprascapular A/V`, `FMA:10663/14319`)**: 극상와(supraspinous fossa) 상방 → 견갑절흔/극관절와절흔(spinoglenoid notch) → 견갑골 외측연 우회 → 회선견갑 동·정맥 연결(`0.10 mm` / `0.00 mm` 접합). 정맥의 극하와 분포 제거, 동맥은 극하와 분지 유지.
4. **흉배 동·정맥 (`thoracodorsal A/V`, `FMA:66320/71213`)**: 견갑골 하각(inferior angle)까지 주행(`0`건 견갑골 관통, `0.00 mm` 접합).
5. **후상완회선정맥 (`posterior circumflex humeral V`, `FMA:71216`)**: 액와정맥 원위부에서 기시하여 상완골 외과경 후방을 우회(`0`건 상완골 관통, 최소 이격 `5.16 mm`).
6. **상둔 동·정맥 (`superior gluteal A/V`, `FMA:18868/18908`)**: 대좌골공 상방(이상근 상연) 통과 후 둔부 천층·심층 분지 생성(`0`건 관골 관통, `0.00 mm` 접합).
7. **하행슬정맥 (`descending genicular V`, `FMA:84256`)**: 양측 대퇴정맥 원위부 및 슬와정맥 근위부/내측상슬정맥 분지 연결(`0.00 mm` 접합).

### 3.4 말초신경 4대 레이어 생성 및 골격·피부 3D 보정
1. **신경 정규화 및 3D 생성**:
   - `신경 명칭.xlsx`의 `313`개 고유 신경 명칭을 Claude API(`claude-opus-5-5`, `effort="low"`, 4영역 병렬 호출)로 `153`종 표준 3D 신경 명세(`excel_nerve_specs.json`)로 정규화하고 양측 생성.
2. **스플라인 중심선 골격·피부 정합 (`refine_nerve_spine`)**:
   - **정량 개선 결과 (`inside_bone` / `out_skin`)**:
     - `nerve_head_neck`: `14.6% → 1.1%` / `43.9% → 3.3%`
     - `nerve_trunk`: `6.3% → 0.5%` / `48.8% → 0.6%`
     - `nerve_upper`: `13.6% → 0.7%` / `15.7% → 1.3%`
     - `nerve_lower`: `11.3% → 1.6%` / `14.1% → 1.8%`
3. **`Nerve 3D 보정.gdoc` 기반 두경부 신경(`nerve_head_neck`) 정밀 보정 (36종 → 39종)**:
   - 실측 두개골·하악골·안와·혈관 랜드마크를 기반으로 Claude API를 통해 **수정 12종 + 신규 3종** 반영:
     - `maxillary_nerve`(신규)에서 안와 하연 아래로 `infraorbital_nerve`가 분지하여 `infraorbital foramen`(`[-29.5, -169.5, 1506.5]`)을 통해 안면(위입술·바깥코가지)으로 분포.
     - `supraorbital_nerve`가 `supraorbital A/V`와 나란히(`~1.8 mm` 가쪽) 전두골 상부(`z = 1612 mm`)까지 연장.
     - `zygomaticotemporal_nerve`의 측두골·전두골 표면 분포 보정 및 삼차신경(V3) 분지 `auriculotemporal_nerve`(신규)를 `STA/STV` 영역에 생성, 이마가지(`auriculotemporal_frontal_branch`, 신규)가 전두골 표면을 거쳐 두정부 `supraorbital_nerve` 영역(`z = 1620 mm`)까지 도달.
     - `facial_nerve` 및 6개 분지(관자·광대·볼·아래턱·목·뒤귓바퀴)를 하악지·관골궁(`x = -68.5`)·하악골 하연(`z = 1418~1420`) 골격 위치에 맞춰 재배치.
   - **최종 `nerve_head_neck` 정합률**: `52,900` verts / `105,488` faces 기준 `inside_bone = 798 (1.5%)`, `out_skin = 1,275 (2.4%)`.
