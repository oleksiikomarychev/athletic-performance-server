# Exercises Catalog Validation & Merge Review Report

- **Status:** PASS
- **Schema Version:** `1.0`
- **Dataset Commit:** `7455efa`
- **Core Exercises:** 157
- **Matched Core Exercises:** 92
- **Extended Exercises:** 1224
- **Cardio Exercises:** 29
- **Calendar Plan IDs Verified:** 63
- **Validation Errors:** 0

## Merge Decisions

| External ID | Dataset Name | Match Status | Decision | Core ID | Core Name | Rationale |
| --- | --- | --- | --- | --- | --- | --- |
| `0017` | Assisted Pull-Up | `candidate_merge` | `rejected` | - | - | Different equipment (leverage/assisted machine vs bodyweight Pull-Up id 24). |
| `0022` | Barbell Pullover to Press | `candidate_merge` | `rejected` | - | - | Distinct hybrid pullover-to-press movement, not Barbell Bench Press (core id 15). |
| `0023` | Barbell Alternate Biceps Curl | `candidate_merge` | `rejected` | - | - | Alternating unilateral curl variant using two bars, distinct from standard bilateral Barbell Biceps Curl (core id 30). |
| `0024` | Barbell Bench Front Squat | `candidate_merge` | `rejected` | - | - | Bench-depth front squat variation, distinct from standard unrestricted Front Squat (core id 36). |
| `0025` | Barbell Bench Press | `exact_match` | `merged` | 15 | Barbell Bench Press | Exact match with core exercise 15 (Barbell Bench Press). |
| `0026` | Barbell Bench Squat | `candidate_merge` | `rejected` | - | - | Bench-depth squat variation, distinct from standard Barbell Back Squat (35) and Barbell Bench Press (15). |
| `0027` | Barbell Bent Over Row | `candidate_merge` | `merged` | 26 | Bent-Over Barbell Row | Exact match with core exercise 26 (Bent-Over Barbell Row). |
| `0028` | Barbell Clean and Press | `candidate_merge` | `rejected` | - | - | Distinct full-body clean and press movement, not Barbell Bench Press (core id 15). |
| `0030` | Barbell Close-Grip Bench Press | `candidate_merge` | `merged` | 61 | Close-Grip Bench Press | Exact match to core exercise 61 (Close-Grip Bench Press) with identical barbell equipment and triceps focus. |
| `0031` | Barbell Curl | `candidate_merge` | `merged` | 30 | Barbell Biceps Curl | Exact match to core exercise 30 (Barbell Biceps Curl) with identical barbell equipment and biceps focus. |
| `0032` | Barbell Deadlift | `candidate_merge` | `merged` | 29 | Deadlift | Exact match to core exercise 29 (Deadlift), which is the standard barbell deadlift. |
| `0033` | Barbell Decline Bench Press | `candidate_merge` | `merged` | 46 | Decline Barbell Bench Press | Exact match to core exercise 46 (Decline Barbell Bench Press) with identical barbell equipment and chest focus. |
| `0036` | Barbell Decline Wide-Grip Press | `candidate_merge` | `rejected` | - | - | Distinct wide-grip variation of Decline Barbell Bench Press (core 46) with flared elbows. |
| `0038` | Barbell Drag Curl | `candidate_merge` | `rejected` | - | - | Drag curl is a distinct biceps curl variation keeping the bar close to the torso, not the standard Barbell Biceps Curl (core 30). |
| `0039` | Barbell Front Chest Squat | `candidate_merge` | `rejected` | - | - | Front chest squat is a distinct front-loaded bar position variant compared to the standard Front Squat (core 36 / 0042). |
| `0041` | Barbell Front Raise | `candidate_merge` | `rejected` | - | - | Different equipment from core exercise 22 (Front Raise, non-barbell). |
| `0042` | Barbell Front Squat | `candidate_merge` | `merged` | 36 | Front Squat | Exact match to core exercise 36 (Front Squat) with identical barbell equipment and front-rack position. |
| `0043` | Barbell Full Squat | `candidate_merge` | `merged` | 35 | Barbell Back Squat | Exact match to core exercise 35 (Barbell Back Squat), describing the standard full-depth barbell back squat. |
| `0044` | Barbell Good Morning | `candidate_merge` | `merged` | 40 | Good Morning | Exact match to core exercise 40 (Good Morning) with identical barbell equipment and hamstring focus. |
| `0045` | Barbell Guillotine Bench Press | `candidate_merge` | `rejected` | - | - | Guillotine press lowers the bar toward the neck with flared elbows, distinct from standard Barbell Bench Press (core 15). |
| `0046` | Barbell Hack Squat | `candidate_merge` | `rejected` | - | - | Free-weight barbell exercise behind the legs differs in equipment from machine Hack Squat (core 38). |
| `0047` | Barbell Incline Bench Press | `candidate_merge` | `merged` | 45 | Incline Barbell Bench Press | Exact match to core exercise 45 (Incline Barbell Bench Press) with identical equipment and target muscle group. |
| `0048` | Barbell Incline Reverse-Grip Press | `candidate_merge` | `rejected` | - | - | Supinated reverse-grip incline press with tucked elbows differs from standard overhand Incline Barbell Bench Press (core 45). |
| `0051` | Barbell Jefferson Squat | `candidate_merge` | `rejected` | - | - | Jefferson squat uses a staggered straddle stance with the bar held below the waist, distinct from Barbell Back Squat (core 35). |
| `0052` | Barbell JM Bench Press | `candidate_merge` | `rejected` | - | - | JM press is a triceps-dominant hybrid press/extension, distinct from standard Barbell Bench Press (core 15). |
| `0053` | Barbell Jump Squat | `candidate_merge` | `rejected` | - | - | Plyometric jump squat is an explosive ballistic variation, distinct from standard Barbell Back Squat (core 35). |
| `0055` | Barbell Lying Close-Grip Press | `candidate_merge` | `rejected_collision` | - | - | Core ID 61 already matched by external_id=0030; kept as extended. |
| `0064` | Barbell One Arm Bent Over Row | `candidate_merge` | `rejected` | - | - | Unilateral one-arm barbell row differs from the bilateral Bent-Over Barbell Row (26). |
| `0069` | Barbell Overhead Squat | `candidate_merge` | `rejected` | - | - | Overhead bar position requires distinct shoulder stability and thoracic mobility compared to Barbell Back Squat (35). |
| `0070` | Barbell Preacher Curl | `candidate_merge` | `rejected` | - | - | Preacher bench support isolates elbow flexion, unlike standing Barbell Biceps Curl (30), Reverse Barbell Curl (59), or Barbell Wrist Curls (176). |
| `0074` | Barbell Rack Pull | `candidate_merge` | `merged` | 119 | Rack Pull | Exact same barbell exercise as core Rack Pull (119). |
| `0079` | Barbell Revers Wrist Curl V. 2 | `candidate_merge` | `rejected` | - | - | Overhand reverse wrist curl targets forearm extensors, whereas Barbell Wrist Curls (176) uses an underhand grip for forearm flexors. |
| `0080` | Barbell Reverse Curl | `candidate_merge` | `merged` | 59 | Reverse Barbell Curl | Exact same exercise and barbell equipment as core Reverse Barbell Curl (59). |
| `0081` | Barbell Reverse Preacher Curl | `candidate_merge` | `rejected` | - | - | Reverse Barbell Curl (59) is performed standing without arm support, whereas Barbell Reverse Preacher Curl uses a preacher bench pad. |
| `0082` | Barbell Reverse Wrist Curl | `candidate_merge` | `rejected` | - | - | Barbell Wrist Curls (176) targets flexors with palms up, Reverse Barbell Curl (59) is elbow flexion, and Reverse Wrist Curl (98) does not match equipment. |
| `0085` | Barbell Romanian Deadlift | `candidate_merge` | `merged` | 39 | Romanian Deadlift | Exact same barbell Romanian deadlift movement and equipment as core exercise 39 (Romanian Deadlift). |
| `0088` | Barbell Seated Calf Raise | `candidate_merge` | `rejected` | - | - | Core Seated Calf Raise (82) uses a seated calf machine rather than a free barbell across the thighs. |
| `0090` | Barbell Seated Good Morning | `candidate_merge` | `rejected` | - | - | Seated Good Morning alters hip range of motion and removes knee/standing stabilization compared to standing Good Morning (40). |
| `0091` | Barbell Seated Overhead Press | `candidate_merge` | `rejected` | - | - | Seated Overhead Press eliminates standing lower-body and core stabilization compared to standing Overhead Press (19). |
| `0095` | Barbell Shrug | `exact_match` | `merged` | 116 | Barbell Shrug | Exact match with core exercise 116 (Barbell Shrug). |
| `0101` | Barbell Speed Squat | `candidate_merge` | `rejected` | - | - | Barbell Speed Squat is a dynamic-effort explosive tempo variation rather than a standard Barbell Back Squat (35). |
| `0102` | Barbell Squat (On Knees) | `candidate_merge` | `rejected` | - | - | Kneeling barbell squat is a distinct kneeling hip-hinge/squat pattern, not a standing Barbell Back Squat (35). |
| `0104` | Barbell Standing Back Wrist Curl | `candidate_merge` | `merged` | 99 | Behind-the-Back Wrist Curl | Exact same exercise and barbell equipment as core exercise 99 (Behind-the-Back Wrist Curl). |
| `0108` | Barbell Standing Leg Calf Raise | `candidate_merge` | `rejected` | - | - | Core candidate 81 (Standing Calf Raise) uses different equipment (machine/generic), whereas this is specifically a barbell standing calf raise. |
| `0110` | Barbell Standing Reverse Grip Curl | `candidate_merge` | `rejected_collision` | - | - | Core ID 59 already matched by external_id=0080; kept as extended. |
| `0114` | Barbell Step-Up | `candidate_merge` | `rejected` | - | - | Core candidate 141 (Step-Up) uses different/general equipment, whereas this is specifically a barbell step-up. |
| `0118` | Barbell Reverse Grip Bent Over Row | `candidate_merge` | `merged` | 72 | Reverse Grip Barbell Row | Matches core exercise 72 (Reverse Grip Barbell Row) with identical barbell equipment and movement. |
| `0120` | Barbell Upright Row | `candidate_merge` | `merged` | 118 | Upright Row | Matches core exercise 118 (Upright Row) with identical barbell equipment and movement; only muscle group label differs. |
| `0122` | Barbell Wide Bench Press | `candidate_merge` | `rejected` | - | - | Wide-grip bench press is a distinct grip variation of core 15 (Barbell Bench Press), just as Close-Grip Bench Press is separate. |
| `0123` | Barbell Wide-Grip Upright Row | `candidate_merge` | `rejected` | - | - | Core candidate 72 (Reverse Grip Barbell Row) is a completely different rowing movement. |
| `0124` | Barbell Wide Squat | `candidate_merge` | `rejected` | - | - | Wide-stance squat is a distinct stance variation of core 35 (Barbell Back Squat) with greater adductor and glute emphasis. |
| `0125` | Barbell Wrist Curl V. 2 | `candidate_merge` | `merged` | 176 | Barbell Wrist Curls | Exact same seated underhand barbell wrist curl exercise and equipment as core 176 (Barbell Wrist Curls). |
| `0126` | Barbell Wrist Curl | `exact_match` | `rejected_collision` | - | - | Core ID 176 already matched by external_id=0125; kept as extended. |
| `0127` | Barbell Zercher Squat | `candidate_merge` | `rejected` | - | - | Zercher squat is a distinct front-loaded squat variation different from core 35 (Barbell Back Squat). |
| `0140` | Biceps Pull-Up | `candidate_merge` | `rejected` | - | - | Categorized as a biceps-focused pull-up variant rather than the general back-focused Pull-Up (core_id 24). |
| `0149` | Cable Alternate Triceps Extension | `candidate_merge` | `rejected` | - | - | Alternating single-arm horizontal/backward triceps extension differs from bilateral Cable Overhead Triceps Extension (core_id 63). |
| `0151` | Cable Bench Press | `candidate_merge` | `rejected` | - | - | Named Cable Bench Press rather than generic Cable Chest Press (core_id 127), so keep distinct under root_exercise_id 127. |
| `0158` | Cable Decline Fly | `candidate_merge` | `rejected` | - | - | Decline cable fly angle differs from both Incline Cable Fly (core_id 52) and Low Cable Fly (core_id 54). |
| `0159` | Cable Decline Seated Wide-Grip Row | `candidate_merge` | `rejected` | - | - | Performed on a decline bench with a wide overhand grip, distinct from standard Seated Cable Row (core_id 27). |
| `0160` | Cable Floor Seated Wide-Grip Row | `candidate_merge` | `rejected` | - | - | Floor-seated wide-grip row setup differs from standard Seated Cable Row (core_id 27). |
| `0161` | Cable Forward Raise | `candidate_merge` | `merged` | 162 | Cable Front Raise | Exact synonym for Cable Front Raise (core_id 162) with identical cable setup and front-raise movement. |
| `0162` | Cable Front Raise | `exact_match` | `rejected_collision` | - | - | Core ID 162 already matched by external_id=0161; kept as extended. |
| `0164` | Cable Front Shoulder Raise | `candidate_merge` | `rejected_collision` | - | - | Core ID 162 already matched by external_id=0161; kept as extended. |
| `0165` | Cable Hammer Curl (With Rope) | `candidate_merge` | `merged` | 175 | Cable Hammer Curls | Same exercise and cable rope equipment as Cable Hammer Curls (core_id 175). |
| `0169` | Cable Incline Bench Press | `candidate_merge` | `rejected` | - | - | Uses cables rather than dumbbells (core_id 17) or barbell (core_id 45). |
| `0170` | Cable Incline Fly (On Stability Ball) | `candidate_merge` | `rejected` | - | - | Performed on a stability ball rather than an incline bench as in standard Incline Cable Fly (core_id 52). |
| `0171` | Cable Incline Fly | `candidate_merge` | `merged` | 52 | Incline Cable Fly | Exact match to Incline Cable Fly (core_id 52) with identical incline bench and low cable setup. |
| `0172` | Cable Incline Pushdown | `candidate_merge` | `rejected` | - | - | Lat-focused incline cable pushdown is distinct from Cable Triceps Pushdown (core_id 32) and Incline Cable Fly (core_id 52). |
| `0173` | Cable Incline Triceps Extension | `candidate_merge` | `rejected` | - | - | Distinct leaning-forward straight-bar overhead variation compared to the standard Cable Overhead Triceps Extension. |
| `0175` | Cable Kneeling Crunch | `candidate_merge` | `merged` | 80 | Cable Crunch | Kneeling rope crunch on a high pulley is the canonical execution of Cable Crunch (core_id 80). |
| `0176` | Cable Kneeling Triceps Extension | `candidate_merge` | `rejected` | - | - | Distinct kneeling posture facing the high pulley compared to standard standing Cable Overhead Triceps Extension. |
| `0178` | Cable Lateral Raise | `exact_match` | `merged` | 159 | Cable Lateral Raise | Exact match to core Cable Lateral Raise (core_id 159). |
| `0179` | Cable Low Fly | `candidate_merge` | `merged` | 54 | Low Cable Fly | Exact same exercise and equipment as Low Cable Fly (core_id 54), differing only in word order. |
| `0180` | Cable Low Seated Row | `candidate_merge` | `merged` | 27 | Seated Cable Row | Seated Cable Row (core_id 27) is performed from a low seated pulley station; exact same movement and equipment. |
| `0185` | Cable Lying Fly | `candidate_merge` | `rejected` | - | - | Performed lying on a flat bench rather than standing incline or low cable fly. |
| `0188` | Cable Middle Fly | `candidate_merge` | `rejected` | - | - | Pulleys are set at mid-chest height rather than incline or low cable fly heights. |
| `0192` | Cable One Arm Lateral Raise | `candidate_merge` | `rejected` | - | - | Unilateral single-arm variation distinct from bilateral Cable Lateral Raise. |
| `0194` | Cable Overhead Triceps Extension (Rope Attachment) | `candidate_merge` | `merged` | 63 | Cable Overhead Triceps Extension | Rope attachment is the standard setup for Cable Overhead Triceps Extension (core_id 63). |
| `0195` | Cable Preacher Curl | `candidate_merge` | `rejected` | - | - | Uses a preacher bench to brace the upper arms, distinct from standing Cable Biceps Curl and Cable Hammer Curls. |
| `0196` | Cable Pull Through (With Rope) | `candidate_merge` | `merged` | 150 | Cable Pull-Through | Exact same movement and equipment as Cable Pull-Through (core_id 150), which canonically uses a rope attachment. |
| `0201` | Cable Pushdown | `candidate_merge` | `merged` | 32 | Cable Triceps Pushdown | Exact match in movement, equipment (cable), and target muscle group with core exercise Cable Triceps Pushdown. |
| `0202` | Cable Rear Delt Row (Stirrups) | `candidate_merge` | `rejected` | - | - | Unilateral rowing movement with elbow flexion differs mechanically from Cable Rear Delt Fly. |
| `0203` | Cable Rear Delt Row (With Rope) | `candidate_merge` | `rejected` | - | - | Bilateral rope rowing motion differs from Cable Rear Delt Fly. |
| `0206` | Cable Reverse Curl | `candidate_merge` | `rejected` | - | - | Pronated reverse grip shifts emphasis to brachioradialis and forearm extensors, distinct from standard supinated Cable Biceps Curl and neutral Cable Hammer Curls. |
| `0210` | Cable Reverse Wrist Curl | `candidate_merge` | `rejected` | - | - | Different equipment (cable vs free-weight Reverse Wrist Curl). |
| `0212` | Cable Seated Crunch | `candidate_merge` | `rejected` | - | - | Seated crunch variation differs in body setup from standard kneeling Cable Crunch. |
| `0213` | Cable Seated High Row (V-Bar) | `candidate_merge` | `rejected` | - | - | High-pulley downward-angled row differs from horizontal Seated Cable Row. |
| `0214` | Cable Seated One Arm Alternate Row | `candidate_merge` | `rejected` | - | - | Alternating unilateral seated row differs from standard bilateral Seated Cable Row. |
| `0215` | Cable Seated Rear Lateral Raise | `candidate_merge` | `rejected` | - | - | Seated rear-delt lateral raise variation differs from standing Cable Lateral Raise. |
| `0216` | Cable Seated Shoulder Internal Rotation | `candidate_merge` | `rejected` | - | - | Seated setup differs from standard standing Cable Internal Rotation. |
| `0218` | Cable Seated Wide-Grip Row | `candidate_merge` | `rejected` | - | - | Wide pronated grip shifts focus to rear delts, rhomboids, and mid traps compared to standard close/neutral Seated Cable Row. |
| `0219` | Cable Shoulder Press | `candidate_merge` | `rejected` | - | - | Vertical overhead shoulder press differs in movement plane and target muscles from Cable Chest Press. |
| `0223` | Cable Side Crunch | `candidate_merge` | `rejected` | - | - | Lateral flexion targeting obliques differs from sagittal spinal flexion in Cable Crunch. |
| `0226` | Cable Standing Crunch | `candidate_merge` | `rejected` | - | - | Standing posture differs from standard kneeling Cable Crunch. |
| `0227` | Cable Standing Fly | `candidate_merge` | `rejected` | - | - | Cable Standing Fly uses chest-height pulleys, whereas candidates Incline Cable Fly (52) and Low Cable Fly (54) target different angles. |
| `0235` | Cable Standing Shoulder External Rotation | `candidate_merge` | `merged` | 167 | Cable External Rotation | Matches core Cable External Rotation (167) with identical cable equipment and standing shoulder external rotation movement. |
| `0237` | Cable Straight Arm Pulldown (With Rope) | `candidate_merge` | `rejected` | - | - | Specifies a rope attachment variant, whereas Straight-Arm Pulldown (66) represents the standard straight-bar cable pulldown (covered by 0238). |
| `0238` | Cable Straight Arm Pulldown | `candidate_merge` | `merged` | 66 | Straight-Arm Pulldown | Exact match to core Straight-Arm Pulldown (66) using standard straight-bar cable setup and identical movement. |
| `0239` | Cable Straight Back Seated Row | `candidate_merge` | `rejected_collision` | - | - | Core ID 27 already matched by external_id=0180; kept as extended. |
| `0241` | Cable Triceps Pushdown (V-Bar) | `candidate_merge` | `rejected` | - | - | Specifies the V-bar attachment variant; keep separate from generic Cable Triceps Pushdown (32) or map as a child variant. |
| `0242` | Cable Tuck Reverse Crunch | `candidate_merge` | `rejected` | - | - | Cable Tuck Reverse Crunch is a supine pelvic-flexion movement, unlike kneeling/standing spinal flexion in Cable Crunch (80). |
| `0244` | Cable Twisting Pull | `candidate_merge` | `rejected` | - | - | Cable Twisting Pull is a single-arm rotational row for lats/back, completely distinct from Cable Pull-Through (150) which is a hip-hinge glute movement. |
| `0246` | Cable Upright Row | `candidate_merge` | `rejected` | - | - | Uses cable equipment whereas Upright Row (118) is barbell/free-weight, and Seated Cable Row (27) is a horizontal row. |
| `0247` | Cable Wrist Curl | `candidate_merge` | `rejected` | - | - | Uses cable equipment rather than free weights in Wrist Curl (92), and targets forearm flexors unlike Cable Biceps/Hammer Curls (58, 175). |
| `0251` | Chest Dip | `exact_match` | `merged` | 49 | Chest Dip | Exact match to core Chest Dip (49). |
| `0258` | Clock Push-Up | `candidate_merge` | `rejected` | - | - | Distinct rotational/unilateral push-up variation compared to standard Push-Up (core_id 18). |
| `0259` | Close-Grip Push-Up | `candidate_merge` | `rejected` | - | - | Close-grip hand placement shifts primary emphasis to the triceps rather than chest as in standard Push-Up (core_id 18). |
| `0276` | Dead Bug | `exact_match` | `merged` | 133 | Dead Bug | Exact match for Dead Bug (core_id 133) with matching equipment and muscle group. |
| `0279` | Decline Push-Up | `candidate_merge` | `rejected` | - | - | Feet-elevated angle targets upper chest more heavily than flat Push-Up (core_id 18). |
| `0283` | Diamond Push-Up | `candidate_merge` | `rejected` | - | - | Diamond hand placement focuses primarily on triceps rather than chest as in standard Push-Up (core_id 18). |
| `0284` | Donkey Calf Raise | `exact_match` | `merged` | 152 | Donkey Calf Raise | Exact match for Donkey Calf Raise (core_id 152) targeting the same calf muscles. |
| `0288` | Dumbbell Around Pullover | `candidate_merge` | `rejected` | - | - | Straight-arm around pullover variant is kept separate from standard Dumbbell Pullover (core_id 73). |
| `0289` | Dumbbell Bench Press | `exact_match` | `merged` | 16 | Dumbbell Bench Press | Exact match for Dumbbell Bench Press (core_id 16) with identical equipment and muscle group. |
| `0290` | Dumbbell Bench Seated Press | `candidate_merge` | `rejected` | - | - | Ambiguous seated bench/shoulder press variant; does not cleanly match Dumbbell Bench Press or Seated Dumbbell Shoulder Press. |
| `0291` | Dumbbell Bench Squat | `candidate_merge` | `rejected` | - | - | Lower-body squat exercise; candidate Dumbbell Bench Press (core_id 16) is an upper-body chest press. |
| `0293` | Dumbbell Bent Over Row | `candidate_merge` | `rejected` | - | - | Different equipment (dumbbells vs barbell in Bent-Over Barbell Row, core_id 26). |
| `0294` | Dumbbell Biceps Curl | `candidate_merge` | `rejected` | - | - | Standard supinated standing dumbbell curl differs from Dumbbell Hammer Curl (core_id 31) and Incline Dumbbell Curl (core_id 56). |
| `0296` | Dumbbell Close-Grip Press | `candidate_merge` | `rejected` | - | - | Dumbbell variation differs in equipment from barbell Close-Grip Bench Press. |
| `0297` | Dumbbell Concentration Curl | `candidate_merge` | `merged` | 57 | Concentration Curl | Exact same movement and dumbbell equipment as core Concentration Curl. |
| `0298` | Dumbbell Cross Body Hammer Curl | `candidate_merge` | `rejected` | - | - | Cross-body movement path toward the opposite shoulder is a distinct variation of Dumbbell Hammer Curl. |
| `0299` | Dumbbell Cuban Press | `candidate_merge` | `rejected` | - | - | Dumbbell Cuban Press is a shoulder rotation and overhead press movement, unrelated to Dumbbell Bench Press. |
| `0301` | Dumbbell Decline Bench Press | `candidate_merge` | `merged` | 53 | Decline Dumbbell Bench Press | Exact same movement and equipment as Decline Dumbbell Bench Press (word order variation). |
| `0302` | Dumbbell Decline Fly | `candidate_merge` | `rejected` | - | - | Decline bench angle targets the lower chest differently from flat Dumbbell Fly. |
| `0303` | Dumbbell Decline Hammer Press | `candidate_merge` | `rejected` | - | - | Neutral-grip (hammer) hand position is a distinct variation of Decline Dumbbell Bench Press. |
| `0305` | Dumbbell Decline Shrug | `candidate_merge` | `rejected` | - | - | Prone position on a decline bench changes the line of pull compared to standing Dumbbell Shrug. |
| `0306` | Dumbbell Decline Triceps Extension | `candidate_merge` | `rejected` | - | - | Lying decline triceps extension differs in body position and resistance profile from Overhead Dumbbell Triceps Extension. |
| `0307` | Dumbbell Decline Twist Fly | `candidate_merge` | `rejected` | - | - | Decline bench angle with wrist rotation is a distinct variation of Dumbbell Fly. |
| `0308` | Dumbbell Fly | `exact_match` | `merged` | 47 | Dumbbell Fly | Exact match to core Dumbbell Fly. |
| `0310` | Dumbbell Front Raise | `candidate_merge` | `merged` | 22 | Front Raise | Exact same movement and dumbbell equipment as core Front Raise. |
| `0312` | Dumbbell Hammer Curl V. 2 | `candidate_merge` | `rejected` | - | - | Secondary variation (V. 2); primary Dumbbell Hammer Curl maps to core ID 31. |
| `0313` | Dumbbell Hammer Curl | `exact_match` | `merged` | 31 | Dumbbell Hammer Curl | Exact match to core Dumbbell Hammer Curl. |
| `0314` | Dumbbell Incline Bench Press | `candidate_merge` | `merged` | 17 | Incline Dumbbell Bench Press | Exact same movement and equipment as Incline Dumbbell Bench Press (word order variation). |
| `0315` | Dumbbell Incline Biceps Curl | `candidate_merge` | `merged` | 56 | Incline Dumbbell Curl | Exact same movement and dumbbell equipment as core Incline Dumbbell Curl. |
| `0316` | Dumbbell Incline Breeding | `candidate_merge` | `rejected` | - | - | Chest exercise on an incline bench, completely different from Incline Dumbbell Curl. |
| `0317` | Dumbbell Incline Curl V. 2 | `candidate_merge` | `rejected` | - | - | Secondary variation (V. 2); primary Dumbbell Incline Curl maps to core ID 56. |
| `0318` | Dumbbell Incline Curl | `candidate_merge` | `rejected_collision` | - | - | Core ID 56 already matched by external_id=0315; kept as extended. |
| `0319` | Dumbbell Incline Fly | `candidate_merge` | `rejected` | - | - | Incline bench angle emphasizes the upper chest compared to flat Dumbbell Fly. |
| `0320` | Dumbbell Incline Hammer Curl | `candidate_merge` | `rejected` | - | - | Combines an incline bench setup with a neutral hammer grip, differing from both standing Dumbbell Hammer Curl and supinated Incline Dumbbell Curl. |
| `0321` | Dumbbell Incline Hammer Press | `candidate_merge` | `rejected` | - | - | Uses a neutral/hammer grip rather than the standard pronated grip of core Incline Dumbbell Bench Press. |
| `0322` | Dumbbell Incline Inner Biceps Curl | `candidate_merge` | `rejected` | - | - | Specific inner-biceps emphasis variation distinct from standard Incline Dumbbell Curl. |
| `0324` | Dumbbell Incline Palm-In Press | `candidate_merge` | `rejected` | - | - | Neutral (palm-in) grip press differs from standard pronated Incline Dumbbell Bench Press. |
| `0325` | Dumbbell Incline Raise | `candidate_merge` | `rejected` | - | - | Shoulder raise exercise, completely different muscle group and movement from Incline Dumbbell Curl. |
| `0327` | Dumbbell Incline Row | `candidate_merge` | `rejected` | - | - | Rowing exercise for the back, unrelated to Incline Dumbbell Curl. |
| `0329` | Dumbbell Incline Shrug | `candidate_merge` | `rejected` | - | - | Incline bench angle shifts trap fiber emphasis compared to standing Dumbbell Shrug. |
| `0330` | Dumbbell Incline Triceps Extension | `candidate_merge` | `rejected` | - | - | Performed on an incline bench rather than upright seated or standing Overhead Dumbbell Triceps Extension. |
| `0331` | Dumbbell Incline Twisted Flyes | `candidate_merge` | `rejected` | - | - | Incline angle plus wrist rotation (twisted fly) differs from flat standard Dumbbell Fly. |
| `0334` | Dumbbell Lateral Raise | `candidate_merge` | `merged` | 21 | Lateral Raises | Exact match with core Lateral Raises (same dumbbell equipment and lateral deltoid movement). |
| `0335` | Dumbbell Lateral to Front Raise | `candidate_merge` | `rejected` | - | - | Combined lateral-and-front raise sequence is distinct from isolated Lateral Raises or Front Raise. |
| `0347` | Dumbbell Lying Pronation | `candidate_merge` | `rejected` | - | - | Core 101 combines both pronation and supination, whereas 0347 is specifically lying pronation on a bench. |
| `0349` | Dumbbell Lying Supination | `candidate_merge` | `rejected` | - | - | Core 101 combines both pronation and supination, whereas 0349 is specifically lying supination on a bench. |
| `0351` | Dumbbell Lying Triceps Extension | `candidate_merge` | `rejected` | - | - | Lying dumbbell triceps extension (skull crusher position) differs from Overhead Dumbbell Triceps Extension (core 62). |
| `0352` | Dumbbell Neutral Grip Bench Press | `candidate_merge` | `rejected` | - | - | Neutral-grip elbows-tucked bench press emphasizes the triceps and uses a different grip/mechanics than standard Dumbbell Bench Press (core 16). |
| `0358` | Dumbbell One Arm Reverse Wrist Curl | `candidate_merge` | `rejected` | - | - | One-arm unilateral dumbbell variation is distinct from the bilateral Reverse Wrist Curl (core 98). |
| `0360` | Dumbbell One Arm Shoulder Press V. 2 | `candidate_merge` | `rejected` | - | - | Secondary V. 2 variant kept separate from the canonical Single-Arm Dumbbell Shoulder Press (core 156) matched by 0361. |
| `0361` | Dumbbell One Arm Shoulder Press | `candidate_merge` | `merged` | 156 | Single-Arm Dumbbell Shoulder Press | Exact match to Single-Arm Dumbbell Shoulder Press (core 156) with identical equipment and movement pattern. |
| `0370` | Dumbbell Peacher Hammer Curl | `candidate_merge` | `rejected` | - | - | Preacher hammer curl is a distinct preacher-bench variation from standing Dumbbell Hammer Curl (core 31). |
| `0372` | Dumbbell Preacher Curl | `candidate_merge` | `rejected` | - | - | Dumbbell Preacher Curl uses a preacher pad with supinated grip, distinct from standing Dumbbell Hammer Curl and reclined Incline Dumbbell Curl. |
| `0373` | Dumbbell Pronate-Grip Triceps Extension | `candidate_merge` | `rejected` | - | - | Pronated-grip grip variation differs from standard Overhead Dumbbell Triceps Extension. |
| `0374` | Dumbbell Prone Incline Curl | `candidate_merge` | `rejected` | - | - | Prone chest-supported incline curl (spider curl angle) differs biomechanically from seated supine Incline Dumbbell Curl. |
| `0375` | Dumbbell Pullover | `exact_match` | `merged` | 73 | Dumbbell Pullover | Exact match with core Dumbbell Pullover. |
| `0378` | Dumbbell Rear Fly | `candidate_merge` | `merged` | 23 | Rear Delt Fly | Same exercise and dumbbell equipment as core Rear Delt Fly. |
| `0380` | Dumbbell Rear Lateral Raise | `candidate_merge` | `rejected` | - | - | Bent-over rear lateral raise targets the posterior deltoids, whereas Lateral Raises targets the lateral deltoids upright. |
| `0383` | Dumbbell Reverse Fly | `candidate_merge` | `rejected` | - | - | Dumbbell Reverse Fly targets the posterior deltoid and upper back, whereas candidate Dumbbell Fly targets the chest. |
| `0385` | Dumbbell Reverse Wrist Curl | `candidate_merge` | `merged` | 98 | Reverse Wrist Curl | Same overhand wrist extension movement and equipment as core Reverse Wrist Curl. |
| `0386` | Dumbbell Rotation Reverse Fly | `candidate_merge` | `rejected` | - | - | Rotation reverse fly targets the posterior deltoid and rotator cuff, whereas candidate Dumbbell Fly targets the chest. |
| `0388` | Dumbbell Seated Alternate Press | `candidate_merge` | `rejected` | - | - | Alternating unilateral press differs from bilateral Seated Dumbbell Shoulder Press. |
| `0391` | Dumbbell Seated Curl | `candidate_merge` | `rejected` | - | - | Seated supinated curl differs from standing Dumbbell Hammer Curl (neutral grip) and reclined Incline Dumbbell Curl. |
| `0392` | Dumbbell Seated Front Raise | `candidate_merge` | `rejected` | - | - | Seated variation eliminates lower-body momentum compared to standard standing Front Raise. |
| `0396` | Dumbbell Seated Lateral Raise | `candidate_merge` | `rejected` | - | - | Seated Lateral Raise is a stricter seated variation distinct from standard standing Lateral Raises. |
| `0404` | Dumbbell Seated Shoulder Press (Parallel Grip) | `candidate_merge` | `rejected` | - | - | Parallel (neutral) grip is a distinct grip variation from standard Seated Dumbbell Shoulder Press (core_id 20). |
| `0405` | Dumbbell Seated Shoulder Press | `candidate_merge` | `merged` | 20 | Seated Dumbbell Shoulder Press | Exact match in movement, posture, and equipment with core Seated Dumbbell Shoulder Press (core_id 20). |
| `0406` | Dumbbell Shrug | `exact_match` | `merged` | 34 | Dumbbell Shrug | Exact match with core Dumbbell Shrug (core_id 34). |
| `0409` | Dumbbell Single Leg Calf Raise | `candidate_merge` | `rejected` | - | - | Core Single-Leg Calf Raise (core_id 83) has different equipment (bodyweight/non-dumbbell), whereas this specifically adds dumbbell loading. |
| `0414` | Dumbbell Standing Alternate Overhead Press | `candidate_merge` | `rejected` | - | - | Alternating unilateral overhead press differs in execution and core stabilization demand from bilateral Standing Dumbbell Shoulder Press (core_id 155). |
| `0417` | Dumbbell Standing Calf Raise | `candidate_merge` | `rejected` | - | - | Core Standing Calf Raise (core_id 81) has different equipment, whereas this is specifically loaded with dumbbells. |
| `0418` | Dumbbell Standing Concentration Curl | `candidate_merge` | `rejected` | - | - | Standing posture with free-hanging arm differs from the seated inner-thigh braced Concentration Curl (core_id 57). |
| `0426` | Dumbbell Standing Overhead Press | `candidate_merge` | `merged` | 155 | Standing Dumbbell Shoulder Press | Exact same exercise and equipment as core #155 Standing Dumbbell Shoulder Press. |
| `0427` | Dumbbell Standing Palms in Press | `candidate_merge` | `rejected` | - | - | Neutral-grip (palms-in) variation differs from the standard pronated Standing Dumbbell Shoulder Press (#155). |
| `0430` | Dumbbell Standing Triceps Extension | `candidate_merge` | `rejected` | - | - | Unilateral standing instructions differ from the general bilateral Overhead Dumbbell Triceps Extension (#62). |
| `0431` | Dumbbell Step-Up | `candidate_merge` | `merged` | 141 | Step-Up | Exact same exercise and equipment as core #141 Step-Up. |
| `0432` | Dumbbell Stiff Leg Deadlift | `candidate_merge` | `rejected` | - | - | Different equipment: uses dumbbells rather than a barbell (core #143 Stiff-Leg Deadlift). |
| `0433` | Dumbbell Straight Arm Pullover | `candidate_merge` | `rejected_collision` | - | - | Core ID 73 already matched by external_id=0375; kept as extended. |
| `0436` | Dumbbell Tate Press | `candidate_merge` | `rejected` | - | - | Tate Press is a triceps isolation extension, not a Dumbbell Bench Press (#16). |
| `0437` | Dumbbell Upright Row | `candidate_merge` | `rejected` | - | - | Different equipment: uses dumbbells instead of a barbell (core #118 Upright Row). |
| `0438` | Dumbbell W-Press | `candidate_merge` | `rejected` | - | - | W-Press is an overhead shoulder press variation, not a flat Dumbbell Bench Press (#16). |
| `0439` | Dumbbell Zottman Curl | `candidate_merge` | `merged` | 60 | Zottman Curl | Exact same exercise and equipment as core #60 Zottman Curl. |
| `0447` | EZ Barbell Curl | `candidate_merge` | `rejected` | - | - | Uses an EZ curl bar with cambered grips rather than a straight barbell (core #30 Barbell Biceps Curl). |
| `0450` | EZ Barbell JM Bench Press | `candidate_merge` | `rejected` | - | - | JM Press is a triceps-focused hybrid press using an EZ bar, distinct from a standard Barbell Bench Press (#15). |
| `0451` | EZ Barbell Reverse Grip Curl | `candidate_merge` | `rejected` | - | - | Uses an EZ curl bar rather than a straight barbell (core #59 Reverse Barbell Curl). |
| `0452` | EZ Barbell Reverse Grip Preacher Curl | `candidate_merge` | `rejected` | - | - | Performed on a preacher bench with an EZ bar, unlike standing Reverse Barbell Curl (core #59). |
| `0471` | Handstand Push-Up | `candidate_merge` | `rejected` | - | - | Handstand Push-Up is a vertical overhead bodyweight press targeting triceps and shoulders, distinct from horizontal Push-Up (18) or Weighted Push-Up (129). |
| `0472` | Hanging Leg Raise | `exact_match` | `merged` | 76 | Hanging Leg Raise | Exact match with core exercise 76 (Hanging Leg Raise) in movement, equipment, and target muscles. |
| `0474` | Hanging Straight Leg Hip Raise | `candidate_merge` | `rejected` | - | - | Specifies a straight-leg hip raise variation distinct from the standard Hanging Leg Raise (76), which already has an exact match (0472). |
| `0475` | Hanging Straight Leg Raise | `candidate_merge` | `rejected` | - | - | Specifies straight-leg execution as a stricter variant of Hanging Leg Raise (76), which already has an exact match (0472). |
| `0476` | Hanging Straight Twisting Leg Hip Raise | `candidate_merge` | `rejected` | - | - | Adds a rotational hip twist to target the obliques, making it distinct from the standard Hanging Leg Raise (76). |
| `0488` | Hyperextension (On Bench) | `candidate_merge` | `rejected` | - | - | Specifies a bench-pad hip placement variation distinct from standard Hyperextensions (172), which already has an exact match (0489). |
| `0489` | Hyperextension | `exact_match` | `merged` | 172 | Hyperextensions | Exact match with core exercise 172 (Hyperextensions) in movement, equipment, and target muscles. |
| `0493` | Incline Push-Up | `candidate_merge` | `rejected` | - | - | Incline Push-Up elevates the hands to reduce resistance and alter pressing angle compared to standard flat Push-Up (18). |
| `0497` | Inverted Row V. 2 | `candidate_merge` | `merged` | 115 | Inverted Row | Exact same bodyweight Inverted Row movement pattern and equipment as core exercise 115 (Inverted Row). |
| `0498` | Inverted Row with Straps | `candidate_merge` | `rejected` | - | - | Uses suspension straps with independent handles allowing natural wrist rotation rather than a fixed barbell as in core Inverted Row (115). |
| `0499` | Inverted Row | `exact_match` | `rejected_collision` | - | - | Core ID 115 already matched by external_id=0497; kept as extended. |
| `0523` | Kettlebell Arnold Press | `candidate_merge` | `rejected` | - | - | Uses kettlebells rather than dumbbells (different center of mass and forearm rack grip compared to core Arnold Press 154). |
| `0533` | Kettlebell Front Squat | `candidate_merge` | `rejected` | - | - | Rejected merge with Front Squat (core_id 36): uses a kettlebell instead of a barbell (same_equipment is false). |
| `0534` | Kettlebell Goblet Squat | `candidate_merge` | `merged` | 137 | Goblet Squat | Confirmed merge with Goblet Squat (core_id 137): exact same goblet squat movement pattern and dumbbell/kettlebell equipment category. |
| `0571` | Lever Alternating Narrow Grip Seated Row | `candidate_merge` | `rejected` | - | - | Rejected merge with Seated Machine Row (69) because this is an alternating unilateral narrow-grip variation rather than a standard bilateral row. |
| `0573` | Lever Back Extension | `candidate_merge` | `rejected` | - | - | Rejected merge with Back Extension (120) because equipment differs (seated leverage machine vs bodyweight/bench hyperextension). |
| `0574` | Lever Bent Over Row | `candidate_merge` | `rejected` | - | - | Rejected merge with Bent-Over Barbell Row (26) because this is a lever-arm row variant rather than the canonical free-barbell row. |
| `0575` | Lever Bicep Curl | `exact_match` | `merged` | 106 | Machine Biceps Curl | Exact match with Machine Biceps Curl (106), matching both movement pattern and machine equipment. |
| `0576` | Lever Chest Press | `exact_match` | `merged` | 50 | Machine Chest Press | Exact match with Machine Chest Press (50) with matching equipment and movement. |
| `0581` | Lever High Row | `exact_match` | `merged` | 74 | Machine High Row | Exact match with Machine High Row (74), sharing the same movement and leverage-machine equipment. |
| `0584` | Lever Lateral Raise | `exact_match` | `merged` | 160 | Machine Lateral Raise | Exact match with Machine Lateral Raise (160) in both movement pattern and machine equipment. |
| `0585` | Lever Leg Extension | `candidate_merge` | `merged` | 44 | Leg Extension | Exact match with Leg Extension (44), sharing the same seated knee-extension movement and machine equipment. |
| `0586` | Lever Lying Leg Curl | `candidate_merge` | `merged` | 145 | Lying Leg Curl | Exact match with Lying Leg Curl (145), sharing the same prone knee-flexion movement and machine equipment. |
| `0587` | Lever Military Press | `candidate_merge` | `merged` | 157 | Machine Shoulder Press | Exact match with Machine Shoulder Press (157), representing the same seated bilateral machine overhead press. |
| `0588` | Lever Narrow Grip Seated Row | `candidate_merge` | `rejected` | - | - | Rejected merge with Seated Machine Row (69) because this is specifically a narrow-grip seated row variation. |
| `0590` | Lever One Arm Shoulder Press | `candidate_merge` | `rejected` | - | - | Rejected merge with Machine Shoulder Press (157) because this is a unilateral single-arm press rather than a bilateral machine shoulder press. |
| `0592` | Lever Preacher Curl | `candidate_merge` | `rejected` | - | - | Rejected merge with Machine Biceps Curl (106) because this is a preacher-pad isolation curl variation rather than a standard seated machine curl. |
| `0594` | Lever Seated Calf Raise | `candidate_merge` | `merged` | 82 | Seated Calf Raise | Exact match for Seated Calf Raise (core_id 82) with matching machine equipment and calves muscle group. |
| `0596` | Lever Seated Fly | `candidate_merge` | `rejected` | - | - | Rejected candidate Seated Machine Row (core_id 69) because it is a back rowing exercise, whereas Lever Seated Fly is a chest fly movement. |
| `0597` | Lever Seated Hip Abduction | `candidate_merge` | `merged` | 151 | Hip Abduction | Exact match for Hip Abduction (core_id 151) with matching machine equipment and glutes muscle group. |
| `0599` | Lever Seated Leg Curl | `candidate_merge` | `merged` | 90 | Seated Leg Curl | Exact match for Seated Leg Curl (core_id 90) with matching machine equipment and hamstrings muscle group. |
| `0603` | Lever Shoulder Press | `exact_match` | `rejected_collision` | - | - | Core ID 157 already matched by external_id=0587; kept as extended. |
| `0605` | Lever Standing Calf Raise | `candidate_merge` | `merged` | 81 | Standing Calf Raise | Exact match for Standing Calf Raise (core_id 81) with matching machine equipment and calves muscle group. |
| `0606` | Lever T Bar Row | `candidate_merge` | `rejected` | - | - | Rejected candidate T-Bar Row (core_id 113) because equipment differs (chest-supported leverage machine vs free-weight T-bar row). |
| `0627` | Mixed Grip Chin-Up | `candidate_merge` | `rejected` | - | - | Rejected candidate Chin-Up (core_id 68) because Mixed Grip Chin-Up uses an asymmetric mixed grip rather than a bilateral supinated grip. |
| `0638` | One Arm Chin-Up | `candidate_merge` | `rejected` | - | - | Unilateral single-arm chin-up variation differs significantly in biomechanics and load from the standard bilateral Chin-Up. |
| `0651` | Pull Up (Neutral Grip) | `candidate_merge` | `merged` | 108 | Neutral-Grip Pull-Up | Exact match with core exercise Neutral-Grip Pull-Up (same movement, neutral grip, and bodyweight equipment). |
| `0652` | Pull-Up | `exact_match` | `merged` | 24 | Pull-Up | Confirmed exact match with core Pull-Up. |
| `0653` | Push-Up (BOSU Ball) | `candidate_merge` | `rejected` | - | - | Uses a BOSU ball unstable surface, making it a distinct stability variation from the standard floor Push-Up. |
| `0655` | Push-Up (On Stability Ball) | `candidate_merge` | `rejected` | - | - | Performed with hands on a stability ball, adding instability that distinguishes it from a standard Push-Up. |
| `0659` | Push-Up (Wall) | `candidate_merge` | `rejected` | - | - | Wall push-up is an upright, reduced-load regression against a wall rather than a standard horizontal Push-Up. |
| `0662` | Push-Up | `exact_match` | `merged` | 18 | Push-Up | Confirmed exact match with core Push-Up. |
| `0663` | Push-Up Medicine Ball | `candidate_merge` | `rejected` | - | - | Performed with hands on a medicine ball, altering grip width and stability compared to a standard floor Push-Up. |
| `0664` | Push-Up to Side Plank | `candidate_merge` | `rejected` | - | - | Hybrid movement combining a Push-Up with a rotational Side Plank, distinct from either exercise alone. |
| `0670` | Rear Pull-Up | `candidate_merge` | `rejected` | - | - | Rear Pull-Up (behind-the-neck variation) alters bar path and shoulder mechanics compared to a standard Pull-Up. |
| `0673` | Reverse Grip Machine Lat Pulldown | `candidate_merge` | `rejected` | - | - | Leverage machine pulldown with independent handles uses different equipment mechanics than standard cable Reverse Grip Lat Pulldown. |
| `0674` | Reverse Grip Pull-Up | `candidate_merge` | `rejected` | - | - | Underhand-grip pull-up differs in grip orientation and biceps emphasis from overhand and neutral-grip pull-up candidates. |
| `0678` | Rocky Pull-Up Pulldown | `candidate_merge` | `rejected` | - | - | Rocky pull-up/pulldown is a distinct named pull-up variation separate from the standard Pull-Up core entry. |
| `0687` | Russian Twist | `exact_match` | `merged` | 135 | Russian Twist | Exact match with core exercise Russian Twist (ID 135). |
| `0688` | Scapular Pull-Up | `candidate_merge` | `rejected` | - | - | Scapular pull-up isolates scapular depression/retraction with locked elbows, unlike a full Pull-Up. |
| `0689` | Seated Leg Raise | `candidate_merge` | `rejected` | - | - | Seated leg raise on a bench differs in posture and loading from Hanging Leg Raise. |
| `0699` | Shoulder Tap Push-Up | `candidate_merge` | `rejected` | - | - | Adds an alternating shoulder-tap anti-rotation phase not present in a standard Push-Up. |
| `0710` | Side Hip Abduction | `candidate_merge` | `rejected` | - | - | Standing bodyweight side hip abduction uses different equipment and mechanics than seated machine Hip Abduction. |
| `0717` | Side Push-Up | `candidate_merge` | `rejected` | - | - | Side push-up is a unilateral side-lying triceps press, distinct from standard bilateral Push-Up variations. |
| `0725` | Single Arm Push-Up | `candidate_merge` | `rejected` | - | - | Single-arm push-up shifts load unilaterally onto one arm, unlike a standard bilateral Push-Up. |
| `0727` | Single Leg Calf Raise (On a Dumbbell) | `candidate_merge` | `rejected` | - | - | Performed with a dumbbell, which differs in equipment from the bodyweight Single-Leg Calf Raise core exercise. |
| `0739` | Sled 45В° Leg Press | `candidate_merge` | `merged` | 37 | Leg Press | Standard 45-degree sled leg press matches core Leg Press (37) in both movement and machine equipment. |
| `0741` | Sled Closer Hack Squat | `candidate_merge` | `rejected` | - | - | Close-stance variation differs from standard shoulder-width Hack Squat (38). |
| `0743` | Sled Hack Squat | `candidate_merge` | `merged` | 38 | Hack Squat | Standard sled hack squat matches core Hack Squat (38) in both movement and machine equipment. |
| `0748` | Smith Bench Press | `candidate_merge` | `merged` | 126 | Smith Machine Bench Press | Exact match to core Smith Machine Bench Press (126) with identical movement and equipment. |
| `0750` | Smith Chair Squat | `candidate_merge` | `rejected` | - | - | Chair/box-style feet-forward squat variation differs from standard Smith Machine Squat (138). |
| `0751` | Smith Close-Grip Bench Press | `candidate_merge` | `rejected` | - | - | Uses Smith machine rather than free barbell (61) and targets triceps with narrow grip rather than standard bench press (126). |
| `0753` | Smith Decline Bench Press | `candidate_merge` | `rejected` | - | - | Decline angle differs from flat Smith Machine Bench Press (126), and equipment differs from free-weight Decline Bench Press (46, 53). |
| `0755` | Smith Hack Squat | `candidate_merge` | `rejected` | - | - | Performed on a Smith machine with feet forward rather than a dedicated Hack Squat sled (38) or standard Smith Machine Squat (138). |
| `0757` | Smith Incline Bench Press | `candidate_merge` | `merged` | 125 | Incline Smith Machine Bench Press | Exact match to core Incline Smith Machine Bench Press (125) with identical movement and equipment. |
| `0760` | Smith Leg Press | `candidate_merge` | `rejected` | - | - | Vertical Smith machine leg press uses a Smith machine rather than a dedicated leg press machine (37). |
| `0765` | Smith Seated Shoulder Press | `candidate_merge` | `rejected` | - | - | Different equipment: Smith machine vs. Seated Dumbbell Shoulder Press. |
| `0766` | Smith Shoulder Press | `candidate_merge` | `rejected` | - | - | Different equipment detail: Smith machine guided bar vs. dedicated shoulder press machine (core 157). |
| `0770` | Smith Squat | `candidate_merge` | `merged` | 138 | Smith Machine Squat | Exact same exercise and equipment as core Smith Machine Squat (138). |
| `0773` | Smith Standing Leg Calf Raise | `candidate_merge` | `rejected` | - | - | Smith machine variation uses different equipment from the standard Standing Calf Raise machine (core 81). |
| `0775` | Smith Upright Row | `candidate_merge` | `rejected` | - | - | Different equipment: Smith machine vs. free-weight Upright Row (core 118). |
| `0778` | Spider Crawl Push Up | `candidate_merge` | `rejected` | - | - | Distinct push-up variation combining a spider knee-to-elbow crunch with each rep, unlike standard Push-Up (core 18). |
| `0795` | Standing Single Leg Curl | `candidate_merge` | `rejected` | - | - | Different equipment: bodyweight exercise vs. machine Standing Leg Curl (core 146). |
| `0803` | Superman Push-Up | `candidate_merge` | `rejected` | - | - | Distinct push-up variation incorporating alternating arm and leg extensions, unlike standard Push-Up (core 18) or Weighted Push-Up (core 129). |
| `0806` | Suspended Push-Up | `candidate_merge` | `rejected` | - | - | Suspended Push-Up uses unstable suspension straps rather than standard floor Push-Up or Weighted Push-Up. |
| `0809` | Suspended Split Squat | `candidate_merge` | `rejected` | - | - | Uses a suspension trainer foot cradle, making it distinct from a standard Split Squat. |
| `0812` | Triceps Dip (Bench Leg) | `candidate_merge` | `rejected` | - | - | Bench-leg variation differs from standard parallel-bar or general Triceps Dip. |
| `0813` | Triceps Dip (Between Benches) | `candidate_merge` | `rejected` | - | - | Requires a two-bench elevated setup, distinct from standard Triceps Dip. |
| `0814` | Triceps Dip | `exact_match` | `merged` | 64 | Triceps Dip | Exact match to core catalog exercise Triceps Dip (core_id 64) with matching equipment and muscle group. |
| `0815` | Triceps Dips Floor | `candidate_merge` | `rejected` | - | - | Low chair/floor-targeted dip variation differs from the general core Triceps Dip entry. |
| `0833` | Weighted Donkey Calf Raise | `candidate_merge` | `rejected` | - | - | Weighted variation with external load differs from standard bodyweight Donkey Calf Raise. |
| `0834` | Weighted Front Raise | `candidate_merge` | `rejected` | - | - | Equipment classification differs (weighted/bodyweight variant vs standard Front Raise). |
| `0841` | Weighted Pull-Up | `candidate_merge` | `rejected` | - | - | Weighted Pull-Up adds external resistance and is distinct from bodyweight Pull-Up. |
| `0846` | Weighted Russian Twist | `candidate_merge` | `rejected` | - | - | Weighted variation using external load differs from standard bodyweight Russian Twist. |
| `0851` | Weighted Sissy Squat | `candidate_merge` | `rejected` | - | - | Weighted Sissy Squat adds external load compared to the bodyweight Sissy Squat (core ID 142). |
| `0860` | Cable Kickback | `candidate_merge` | `merged` | 105 | Cable Triceps Kickback | Exact match for Cable Triceps Kickback (core ID 105) with matching cable equipment and triceps movement. |
| `0861` | Cable Seated Row | `candidate_merge` | `rejected_collision` | - | - | Core ID 27 already matched by external_id=0180; kept as extended. |
| `0863` | Dumbbell Lying External Shoulder Rotation | `candidate_merge` | `rejected` | - | - | Side-lying posture is a specific position variation of generic Dumbbell External Rotation (core ID 168). |
| `0864` | Dumbbell Upright Shoulder External Rotation | `candidate_merge` | `rejected` | - | - | Standing 90/90 upright variation has a distinct arm position and resistance profile from generic Dumbbell External Rotation (core ID 168). |
| `0866` | Weighted Hanging Leg-Hip Raise | `candidate_merge` | `rejected` | - | - | Weighted variation with hip curl differs from unweighted Hanging Leg Raise (core ID 76). |
| `0868` | Cable Curl | `candidate_merge` | `merged` | 58 | Cable Biceps Curl | Exact match for Cable Biceps Curl (core ID 58) with identical cable equipment and supinated curl mechanics. |
| `0869` | Lever Shoulder Press V. 2 | `candidate_merge` | `rejected` | - | - | Specific plate-loaded leverage machine variant (V. 2) differs from generic Machine Shoulder Press (core ID 157). |
| `0873` | Cable Reverse Crunch | `candidate_merge` | `rejected` | - | - | Supine pelvic-curl reverse crunch is a distinct movement from kneeling/standing Cable Crunch (core ID 80). |
| `0974` | Band Close-Grip Pulldown | `candidate_merge` | `rejected` | - | - | Different equipment: uses an elastic resistance band rather than a cable lat pulldown machine. |
| `0976` | Band Concentration Curl | `candidate_merge` | `rejected` | - | - | Different equipment: uses a resistance band instead of a dumbbell. |
| `0978` | Band Front Raise | `candidate_merge` | `rejected` | - | - | Different equipment: uses an elastic resistance band rather than dumbbells or a cable pulley machine. |
| `0979` | Band Horizontal Pallof Press | `candidate_merge` | `rejected` | - | - | Different equipment: uses a resistance band rather than a cable pulley machine. |
| `0991` | Band Pull Through | `candidate_merge` | `rejected` | - | - | Different equipment: uses an elastic resistance band rather than a cable pulley machine. |
| `0994` | Band Reverse Wrist Curl | `candidate_merge` | `rejected` | - | - | Different equipment: uses a resistance band instead of a barbell or dumbbell. |
| `0999` | Band Single Leg Calf Raise | `candidate_merge` | `rejected` | - | - | Uses a resistance band rather than bodyweight, dumbbells, or machine resistance as in core Single-Leg Calf Raise. |
| `1000` | Band Single Leg Reverse Calf Raise | `candidate_merge` | `rejected` | - | - | Band-resisted reverse variation with different equipment than core Single-Leg Calf Raise. |
| `1008` | Band Step-Up | `candidate_merge` | `rejected` | - | - | Uses a resistance band around the thighs rather than bodyweight or free weights as in core Step-Up. |
| `1009` | Band Stiff Leg Deadlift | `candidate_merge` | `rejected` | - | - | Uses a resistance band rather than a barbell as in core Stiff-Leg Deadlift. |
| `1015` | Band Vertical Pallof Press | `candidate_merge` | `rejected` | - | - | Band-specific vertical Pallof press variant; distinct equipment detail (band) and naming from core Pallof Press. |
| `1016` | Band Wrist Curl | `candidate_merge` | `rejected` | - | - | Uses a resistance band rather than a barbell or dumbbell as in core Wrist Curl. |
| `1017` | Band Y-Raise | `candidate_merge` | `rejected` | - | - | Uses a resistance band rather than dumbbells or cables as in core Y-Raise. |
| `1253` | Lever Donkey Calf Raise | `candidate_merge` | `rejected_collision` | - | - | Core ID 152 already matched by external_id=0284; kept as extended. |
| `1256` | Barbell Reverse Grip Decline Bench Press | `candidate_merge` | `rejected` | - | - | Reverse grip alters elbow path and upper-chest/triceps emphasis compared to standard Decline Barbell Bench Press (core_id 46). |
| `1257` | Barbell Reverse Grip Incline Bench Press | `candidate_merge` | `rejected` | - | - | Reverse grip creates distinct clavicular pectoral and triceps recruitment compared to standard Incline Barbell Bench Press (core_id 45). |
| `1258` | Barbell Wide Reverse Grip Bench Press | `candidate_merge` | `rejected` | - | - | Wide reverse grip changes joint mechanics and upper-chest emphasis compared to standard Barbell Bench Press (core_id 15). |
| `1261` | Cable Decline Press | `candidate_merge` | `rejected` | - | - | Decline press angle targets lower pectoral fibers differently from standard horizontal Cable Chest Press (core_id 127). |
| `1270` | Cable Upper Chest Crossovers | `candidate_merge` | `rejected` | - | - | Specifically targets the upper chest with a distinct line of pull compared to standard Cable Crossover (core_id 48). |
| `1273` | Clap Push Up | `candidate_merge` | `rejected` | - | - | Plyometric explosive push-up with an airborne clap differs in power demand and execution from standard Push-Up (core_id 18). |
| `1274` | Deep Push Up | `candidate_merge` | `rejected` | - | - | Performed on elevated dumbbells for increased range of motion rather than flat-floor bodyweight Push-Up (core_id 18). |
| `1275` | Drop Push Up | `candidate_merge` | `rejected` | - | - | Drop-knee push-up variation modifies mechanical load and eccentric/concentric pattern compared to standard Push-Up (core_id 18). |
| `1277` | Dumbbell Fly on Exercise Ball | `candidate_merge` | `rejected` | - | - | Performed on an unstable exercise ball requiring hip-bridge and core stabilization rather than a flat bench Dumbbell Fly (core_id 47). |
| `1281` | Dumbbell Incline One Arm Press | `candidate_merge` | `rejected` | - | - | Unilateral one-arm incline press requires anti-rotation core stability and differs from the bilateral core Incline Dumbbell Bench Press (id 17). |
| `1283` | Dumbbell Incline Press on Exercise Ball | `candidate_merge` | `rejected` | - | - | Performed on an unstable exercise ball rather than an incline bench, changing equipment setup and core stabilization demands compared to Incline Dumbbell Bench Press (id 17). |
| `1295` | Dumbbell Pullover on Exercise Ball | `candidate_merge` | `rejected` | - | - | Performed on an exercise ball rather than a bench, introducing instability and hip-bridge engagement absent in the core Dumbbell Pullover (id 73). |
| `1299` | Lever Incline Chest Press | `candidate_merge` | `rejected` | - | - | Plate-loaded incline leverage press targets the upper chest at an upward angle, differing from standard flat Machine Chest Press (id 50) and Incline Smith Machine Bench Press (id 125). |
| `1300` | Lever Decline Chest Press | `candidate_merge` | `rejected` | - | - | Decline-angled leverage press targets the lower pectoral fibers and differs from standard flat Machine Chest Press (id 50). |
| `1301` | Machine Inner Chest Press | `candidate_merge` | `rejected` | - | - | Inner/converging close-grip chest press variation differs from standard Machine Chest Press (id 50). |
| `1306` | Plyo Push Up | `candidate_merge` | `rejected` | - | - | Plyo Push-Up is an explosive plyometric variation distinct from standard Push-Up (18) and Weighted Push-Up (129). |
| `1307` | Push Up on BOSU Ball | `candidate_merge` | `rejected` | - | - | Unstable BOSU ball surface alters balance demands and equipment compared to standard Push-Up (18). |
| `1308` | Smith Wide Grip Bench Press | `candidate_merge` | `rejected` | - | - | Wide grip changes joint mechanics and pectoral emphasis compared to standard Smith Machine Bench Press (126). |
| `1310` | Weighted Drop Push Up | `candidate_merge` | `rejected` | - | - | Weighted Drop Push-Up uses dynamic explosive hand-width transitions unlike standard Weighted Push-Up (129). |
| `1311` | Wide Hand Push Up | `candidate_merge` | `rejected` | - | - | Wide-hand placement shifts emphasis toward the pectorals compared to standard Push-Up (18). |
| `1313` | Lever Unilateral Row | `candidate_merge` | `rejected` | - | - | Unilateral single-arm execution differs from bilateral Seated Machine Row (69) and Machine High Row (74). |
| `1314` | Back Extension on Exercise Ball | `candidate_merge` | `rejected` | - | - | Performed on an unstable exercise ball rather than a Roman chair/hyperextension bench as in Back Extension (120). |
| `1317` | Barbell Reverse Grip Incline Bench Row | `candidate_merge` | `rejected` | - | - | Chest-supported incline bench position removes lower-back stabilization unlike free-standing Reverse Grip Barbell Row (72). |
| `1320` | Cable Rope Crossover Seated Row | `candidate_merge` | `rejected` | - | - | Rope crossover pull path and attachment differ from standard close-grip Seated Cable Row (27). |
| `1321` | Cable Rope Elevated Seated Row | `candidate_merge` | `rejected` | - | - | Elevated seat angle and rope attachment differ from standard Seated Cable Row (27). |
| `1323` | Cable Rope Seated Row | `candidate_merge` | `rejected` | - | - | Rope attachment alters grip flare and rear-delt/mid-back mechanics compared to standard V-bar Seated Cable Row (27). |
| `1324` | Cable Upper Row | `candidate_merge` | `rejected` | - | - | Standing upper-chest cable pull targets upper back and rear delts differently than Seated Cable Row (27). |
| `1326` | Chin-Up | `exact_match` | `merged` | 68 | Chin-Up | Exact match to core exercise Chin-Up (68). |
| `1327` | Close Grip Chin-Up | `candidate_merge` | `rejected` | - | - | Lats-focused close-grip chin-up differs in target muscle group from Close-Grip Chin-Up (Biceps Focus) (107) and grip width from Chin-Up (68). |
| `1349` | Lever Reverse T-Bar Row | `candidate_merge` | `rejected` | - | - | Rejected merge with T-Bar Row (113): Lever Reverse T-Bar Row uses a chest-supported leverage machine rather than a free-weight T-bar setup. |
| `1350` | Lever Seated Row | `candidate_merge` | `merged` | 69 | Seated Machine Row | Exact match with Seated Machine Row (69): identical chest-supported seated machine row pattern and machine equipment. |
| `1356` | Lever One Arm Lateral High Row | `candidate_merge` | `rejected` | - | - | Unilateral lever variation differs from the bilateral Machine High Row (core_id 74). |
| `1359` | Smith Bent Over Row | `candidate_merge` | `rejected` | - | - | Uses a Smith machine rather than a free barbell (Bent-Over Barbell Row, core_id 26). |
| `1367` | Wide Grip Rear Pull-Up | `candidate_merge` | `rejected` | - | - | Behind-the-neck (rear) pull-up variation is distinct from the standard Wide-Grip Pull-Up (core_id 67). |
| `1372` | Barbell Standing Calf Raise | `candidate_merge` | `rejected` | - | - | Equipment differs from generic/machine Standing Calf Raise (core_id 81, same_equipment: false). |
| `1373` | Bodyweight Standing Calf Raise | `candidate_merge` | `rejected` | - | - | Bodyweight variation differs in equipment from Standing Calf Raise (core_id 81, same_equipment: false). |
| `1375` | Cable Standing Calf Raise | `candidate_merge` | `rejected` | - | - | Cable resistance variation differs in equipment from Standing Calf Raise (core_id 81, same_equipment: false). |
| `1379` | Dumbbell Seated Calf Raise | `candidate_merge` | `rejected` | - | - | Dumbbell equipment differs from machine-based Seated Calf Raise (core_id 82, same_equipment: false). |
| `1383` | Hack Calf Raise | `candidate_merge` | `rejected` | - | - | Performed on an angled hack squat sled machine, unlike vertical Standing Calf Raise (81), Seated Calf Raise (82), or Donkey Calf Raise (152). |
| `1386` | One Leg Donkey Calf Raise | `candidate_merge` | `rejected` | - | - | Single-leg bodyweight donkey variation differs from bilateral Donkey Calf Raise (152) and upright Single-Leg Calf Raise (83). |
| `1387` | One Leg Floor Calf Raise | `candidate_merge` | `rejected` | - | - | Flat-floor variation has limited ankle dorsiflexion ROM compared to standard elevated Single-Leg Calf Raise (83). |
| `1391` | Sled Calf Press on Leg Press | `candidate_merge` | `merged` | 153 | Calf Press (Leg Press) | Exact match in movement and sled leg-press equipment to core Calf Press (Leg Press) (153). |
| `1392` | Sled One Leg Calf Press on Leg Press | `candidate_merge` | `rejected` | - | - | Unilateral one-leg calf press differs from bilateral Calf Press (Leg Press) (153). |
| `1395` | Smith Seated One Leg Calf Raise | `candidate_merge` | `rejected` | - | - | Single-leg seated Smith machine variation differs from bilateral machine Seated Calf Raise (82). |
| `1397` | Standing Calves | `candidate_merge` | `rejected` | - | - | Bodyweight standing calf raise differs in equipment from machine-based Standing Calf Raise (81). |
| `1409` | Barbell Glute Bridge | `exact_match` | `merged` | 148 | Barbell Glute Bridge | Exact match in movement and barbell equipment to core Barbell Glute Bridge (148). |
| `1429` | Wide Grip Pull-Up | `exact_match` | `merged` | 67 | Wide-Grip Pull-Up | Exact match to core Wide-Grip Pull-Up (ID 67, bodyweight, Lats). |
| `1437` | Dumbbell Finger Curls | `candidate_merge` | `rejected` | - | - | Dumbbell Finger Curls isolate finger flexion in the forearms, whereas Dumbbell Hammer Curl (31) and Incline Dumbbell Curl (56) are elbow-flexion exercises targeting the biceps. |
| `1451` | Lever Seated Dip | `candidate_merge` | `rejected` | - | - | Lever Seated Dip targets triceps and chest, whereas candidate core_id 69 is Seated Machine Row for back. |
| `1452` | Lever Seated Crunch | `candidate_merge` | `rejected` | - | - | Lever Seated Crunch targets the rectus abdominis, whereas candidate core_id 69 is Seated Machine Row for back. |
| `1459` | Dumbbell Romanian Deadlift | `candidate_merge` | `rejected` | - | - | Uses dumbbells, whereas candidate core_id 39 (Romanian Deadlift) represents the barbell variation. |
| `1460` | Walking Lunge | `exact_match` | `merged` | 43 | Walking Lunge | Exact match with core exercise Walking Lunge (core_id 43). |
| `1461` | Barbell Full Squat (Back Pov) | `candidate_merge` | `rejected_collision` | - | - | Core ID 35 already matched by external_id=0043; kept as extended. |
| `1467` | Push-Up on Lower Arms | `candidate_merge` | `rejected` | - | - | Forearm/sphinx triceps push-up differs in starting position and mechanics from standard Push-Up (core_id 18). |
| `1479` | Lever Incline Chest Press V. 2 | `candidate_merge` | `rejected` | - | - | Incline chest press targets upper pectorals at an incline angle, distinct from flat Machine Chest Press (core_id 50). |
| `1489` | Sissy Squat | `exact_match` | `merged` | 142 | Sissy Squat | Exact match with core exercise Sissy Squat (core_id 142). |
| `1490` | Standing Calf Raise (On a Staircase) | `candidate_merge` | `rejected` | - | - | Bodyweight staircase variation uses different equipment than loaded core_id 81 (Standing Calf Raise). |
| `1623` | Dumbbell Palms in Incline Bench Press | `candidate_merge` | `rejected` | - | - | Uses a neutral (palms-in) close-elbow grip emphasizing the triceps rather than the standard pronated-grip Incline Dumbbell Bench Press (core_id 17). |
| `1624` | Dumbbell Reverse Bench Press | `candidate_merge` | `rejected` | - | - | Reverse-grip dumbbell bench press uses a supinated grip that shifts emphasis to the upper chest and triceps, making it distinct from standard Dumbbell Bench Press (16), Incline Dumbbell Bench Press (17), and Decline Dumbbell Bench Press (53). |
| `1625` | Smith Machine Decline Close Grip Bench Press | `candidate_merge` | `rejected` | - | - | Differs from Smith Machine Bench Press (126) and Incline Smith Machine Bench Press (125) by decline angle and triceps-focused close grip, and differs from Close-Grip Bench Press (61) in equipment (Smith machine vs barbell) and bench angle. |
| `1626` | Smith Machine Reverse Decline Close Grip Bench Press | `candidate_merge` | `rejected` | - | - | Combines a decline bench angle, close grip, and reverse (underhand) grip in a Smith machine, which is distinct from flat Smith Machine Bench Press (126). |
| `1629` | Barbell Standing Wide Grip Biceps Curl | `candidate_merge` | `rejected` | - | - | Wide grip shifts emphasis toward the short head of the biceps, distinguishing it from standard shoulder-width Barbell Biceps Curl (30). |
| `1631` | Cable Concentration Curl | `candidate_merge` | `rejected` | - | - | Uses a cable pulley rather than a dumbbell like Concentration Curl (57), and uses a braced seated unilateral concentration setup distinct from standard Cable Biceps Curl (58) and Cable Hammer Curls (175). |
| `1632` | Cable Drag Curl | `candidate_merge` | `rejected` | - | - | Drag curl pulls the elbows backward along the torso rather than flexing at a fixed elbow position, making its biomechanics distinct from Cable Biceps Curl (58) and Cable Hammer Curls (175). |
| `1634` | Cable Lying Bicep Curl | `candidate_merge` | `rejected` | - | - | Performed supine on a bench to eliminate torso momentum and alter the cable resistance curve compared to standing Cable Biceps Curl (58). |
| `1636` | Cable Overhead Curl | `candidate_merge` | `rejected` | - | - | Overhead high-pulley arm position places the biceps in shoulder flexion, creating a different resistance profile from standard Cable Biceps Curl (58) and Cable Hammer Curls (175). |
| `1638` | Cable Pulldown Bicep Curl | `candidate_merge` | `rejected` | - | - | Pulls downward from a high pulley rather than upward from a low pulley, altering the line of pull compared to standard Cable Biceps Curl (58). |
| `1639` | Cable Rope Hammer Preacher Curl | `candidate_merge` | `rejected` | - | - | Uses a preacher bench pad to lock the upper arms, distinguishing it from standing Cable Hammer Curls (175). |
| `1641` | Cable Seated Curl | `candidate_merge` | `rejected` | - | - | Seated posture stabilizes the hips and alters torso leverage compared to standing Cable Biceps Curl (58), Cable Hammer Curls (175), and Seated Cable Row (27). |
| `1644` | Cable Squatting Curl | `candidate_merge` | `rejected` | - | - | Performed in a static squat position to brace the elbows, distinguishing it from standing Cable Biceps Curl (58) and Cable Hammer Curls (175). |
| `1646` | Dumbbell Alternate Hammer Preacher Curl | `candidate_merge` | `rejected` | - | - | Performed braced on a preacher bench pad with alternating arms, distinguishing it from standard Dumbbell Hammer Curl (31). |
| `1648` | Dumbbell Alternate Seated Hammer Curl | `candidate_merge` | `rejected` | - | - | Seated alternating variation eliminates lower-body drive compared to standard Dumbbell Hammer Curl (31). |
| `1659` | Dumbbell Hammer Curl on Exercise Ball | `candidate_merge` | `rejected` | - | - | Performed seated on an exercise ball for stability demand, distinct from standing standard Dumbbell Hammer Curl (core ID 31). |
| `1663` | Dumbbell One Arm Hammer Preacher Curl | `candidate_merge` | `rejected` | - | - | Unilateral preacher-bench hammer curl isolates the arm on a pad and differs from standing bilateral Dumbbell Hammer Curl (core ID 31). |
| `1664` | Dumbbell High Curl | `candidate_merge` | `rejected` | - | - | Standing high supinated curl differs from both Dumbbell Hammer Curl (ID 31) and Incline Dumbbell Curl (ID 56). |
| `1666` | Dumbbell One Arm Prone Hammer Curl | `candidate_merge` | `rejected` | - | - | Prone one-arm bench hammer curl differs in body position and unilateral setup from standing bilateral Dumbbell Hammer Curl (core ID 31). |
| `1669` | Dumbbell One Arm Seated Hammer Curl | `candidate_merge` | `rejected` | - | - | Unilateral seated thigh-braced hammer curl differs from standing standard Dumbbell Hammer Curl (core ID 31). |
| `1671` | Dumbbell One Arm Standing Hammer Curl | `candidate_merge` | `rejected` | - | - | Unilateral single-arm standing variation is distinct from the bilateral Dumbbell Hammer Curl (core ID 31). |
| `1674` | Dumbbell Prone Incline Hammer Curl | `candidate_merge` | `rejected` | - | - | Chest-supported prone incline hammer curl differs from standing Dumbbell Hammer Curl (ID 31) and supine Incline Dumbbell Curl (ID 56). |
| `1678` | Dumbbell Seated Hammer Curl | `candidate_merge` | `rejected` | - | - | Seated posture variation differs from the general/standing Dumbbell Hammer Curl in the core catalog. |
| `1683` | Smith Machine Bicep Curl | `candidate_merge` | `rejected` | - | - | Standing Smith machine barbell curl differs mechanically from a seated Machine Biceps Curl. |
| `1700` | Dumbbell Push Press | `candidate_merge` | `rejected` | - | - | Dumbbell Push Press is a standing explosive overhead press, whereas candidate 16 is Dumbbell Bench Press. |
| `1719` | Barbell Incline Close Grip Bench Press | `candidate_merge` | `rejected` | - | - | Differs from flat Close-Grip Bench Press (61) by using an incline bench and from Incline Barbell Bench Press (45) by using a close triceps-focused grip. |
| `1721` | Barbell Reverse Grip Skullcrusher | `candidate_merge` | `rejected` | - | - | Candidate Reverse Grip Barbell Row (72) is a back pulling movement, whereas this is a triceps elbow-extension exercise. |
| `1722` | Cable High Pulley Overhead Tricep Extension | `candidate_merge` | `rejected_collision` | - | - | Core ID 63 already matched by external_id=0194; kept as extended. |
| `1723` | Cable One Arm Tricep Pushdown | `candidate_merge` | `merged` | 103 | Single-Arm Cable Triceps Pushdown | Exact same unilateral cable pushdown movement and equipment as Single-Arm Cable Triceps Pushdown (103). |
| `1724` | Cable Rope High Pulley Overhead Tricep Extension | `candidate_merge` | `rejected_collision` | - | - | Core ID 63 already matched by external_id=0194; kept as extended. |
| `1725` | Cable Rope Incline Tricep Extension | `candidate_merge` | `rejected` | - | - | Uses an incline bench setup, distinguishing it from the standard standing Cable Overhead Triceps Extension (63). |
| `1728` | Cable Two Arm Tricep Kickback | `candidate_merge` | `rejected` | - | - | Bilateral two-arm cable kickback performed with both arms simultaneously, whereas Cable Triceps Kickback (105) is typically unilateral. |
| `1731` | Dumbbell Close Grip Press | `candidate_merge` | `rejected` | - | - | Uses dumbbells instead of a barbell, differing in equipment from Close-Grip Bench Press (61). |
| `1732` | Dumbbell Forward Lunge Triceps Extension | `candidate_merge` | `rejected` | - | - | Combines a forward lunge hold with an overhead triceps extension, unlike the stationary Overhead Dumbbell Triceps Extension (62). |
| `1743` | Dumbbell Twisting Bench Press | `candidate_merge` | `rejected` | - | - | Includes deliberate wrist pronation/supination rotation and tucked-elbow triceps emphasis, differing from standard Dumbbell Bench Press. |
| `1751` | Barbell Pin Presses | `candidate_merge` | `merged` | 123 | Pin Press | Matches core Pin Press in exact movement pattern and barbell equipment, differing only by pluralized name and triceps muscle-group tag. |
| `1755` | Weighted Tricep Dips | `candidate_merge` | `rejected` | - | - | Weighted variation with external load, distinct from unweighted core Triceps Dip (paralleling Push-Up vs Weighted Push-Up). |
| `1756` | Barbell Single Leg Deadlift | `candidate_merge` | `rejected` | - | - | Uses a barbell whereas core Single-Leg Romanian Deadlift uses dumbbells/different equipment. |
| `1757` | Dumbbell Single Leg Deadlift | `candidate_merge` | `rejected` | - | - | Tagged specifically as a glute-focused single-leg deadlift variation rather than hamstring-focused Single-Leg Romanian Deadlift. |
| `1760` | Dumbbell Goblet Squat | `candidate_merge` | `rejected_collision` | - | - | Core ID 137 already matched by external_id=0534; kept as extended. |
| `1763` | Shoulder Grip Pull-Up | `candidate_merge` | `rejected_collision` | - | - | Core ID 24 already matched by external_id=0652; kept as extended. |
| `1764` | Hanging Leg Hip Raise | `candidate_merge` | `rejected` | - | - | Named variation emphasizing hip raise/pelvic tilt at the top, distinct from standard Hanging Leg Raise. |
| `1775` | Side Plank Hip Adduction | `candidate_merge` | `rejected` | - | - | Side Plank (131) is a static core hold, whereas Side Plank Hip Adduction adds dynamic lower-body leg elevation targeting the hip/adductor musculature. |
| `2133` | Farmers Walk | `candidate_merge` | `merged` | 117 | Farmer's Walk | Exact same exercise (Farmer's Walk) and dumbbell equipment; only apostrophe punctuation and muscle group tag differ. |
| `2137` | Dumbbell Arnold Press | `candidate_merge` | `merged` | 154 | Arnold Press | Exact same exercise and dumbbell equipment; Arnold Press in the core catalog is performed with dumbbells. |
| `2144` | Cable Seated Chest Press | `candidate_merge` | `rejected` | - | - | Seated bench-supported variation of Cable Chest Press; distinct stability and setup from standard standing Cable Chest Press (127). |
| `2187` | Barbell Reverse Close-Grip Bench Press | `candidate_merge` | `rejected` | - | - | Uses a reverse (underhand/supinated) grip rather than the standard overhand grip of Close-Grip Bench Press (61). |
| `2188` | Dumbbell Seated Triceps Extension | `candidate_merge` | `rejected` | - | - | Explicitly seated bench variation, distinct from the general Overhead Dumbbell Triceps Extension (62) and paired with a separate dual-dumbbell entry. |
| `2189` | Dumbbells Seated Triceps Extension | `candidate_merge` | `rejected` | - | - | Seated two-dumbbell naming variant distinct from the generic Overhead Dumbbell Triceps Extension (62). |
| `2287` | Lever Alternate Leg Press | `candidate_merge` | `rejected` | - | - | Unilateral alternating leg press differs from the bilateral Leg Press (core_id 37). |
| `2289` | Lever Calf Press | `candidate_merge` | `rejected` | - | - | Shoulder-loaded lever calf press differs in setup and biomechanics from Calf Press (Leg Press) (core_id 153). |
| `2294` | Dumbbell Zottman Preacher Curl | `candidate_merge` | `rejected` | - | - | Preacher bench stabilization distinguishes this variation from the standing free-arm Zottman Curl (core_id 60). |
| `2298` | Inverted Row on Bench | `candidate_merge` | `rejected` | - | - | Performing inverted rows using a bench setup differs from the standard bar-based Inverted Row (core_id 115). |
| `2300` | Inverted Row Bent Knees | `candidate_merge` | `rejected` | - | - | Bent-knee regression alters load distribution compared to the standard straight-leg Inverted Row (core_id 115). |
| `2318` | Lever Shoulder Press V. 3 | `candidate_merge` | `rejected` | - | - | Specific leverage shoulder press machine variant (V. 3) differs from generic Machine Shoulder Press (core_id 157). |
| `2327` | Dumbbell Reverse Grip Row | `candidate_merge` | `rejected` | - | - | Uses dumbbells instead of a barbell, unlike Reverse Grip Barbell Row (core_id 72). |
| `2368` | Split Squats | `exact_match` | `merged` | 140 | Split Squat | Exact match to core exercise 140 (Split Squat). |
| `2397` | Dumbbell Scott Press | `candidate_merge` | `rejected` | - | - | Candidate 16 (Dumbbell Bench Press) is a horizontal chest press, whereas Dumbbell Scott Press is a shoulder press variation. |
| `2399` | Cable Seated Twist | `candidate_merge` | `rejected` | - | - | Candidate 27 (Seated Cable Row) is a back pulling exercise, whereas Cable Seated Twist is a core rotational movement. |
| `2402` | Dumbbell Hammer Curls (With Arm Blaster) | `candidate_merge` | `rejected` | - | - | Uses an Arm Blaster accessory that restricts upper-arm movement, making it a distinct equipment variant from standard Dumbbell Hammer Curl (core 31). |
| `2405` | Cable Triceps Pushdown (V-Bar) (With Arm Blaster) | `candidate_merge` | `rejected` | - | - | Candidate 103 is a single-arm pushdown without a V-bar or arm blaster; this is a bilateral V-bar pushdown with an arm blaster. |
| `2407` | Barbell Biceps Curl (With Arm Blaster) | `candidate_merge` | `rejected` | - | - | Uses an Arm Blaster accessory to lock upper-arm position, making it a distinct equipment variant from standard Barbell Biceps Curl (core 30). |
| `2432` | EZ-Bar Close-Grip Bench Press | `candidate_merge` | `rejected` | - | - | Uses an EZ-bar with semi-angled grip geometry rather than a straight barbell as in core 61 (Close-Grip Bench Press). |
| `2462` | Chest Dip on Straight Bar | `candidate_merge` | `rejected` | - | - | Straight-bar chest dip has distinct bar geometry and torso mechanics compared to standard parallel-bar Chest Dip (core 49). |
| `2736` | Lever Reverse Grip Lateral Pulldown | `candidate_merge` | `rejected` | - | - | Plate-loaded leverage machine differs in equipment and fixed arc from standard cable Reverse Grip Lat Pulldown. |
| `2796` | Dumbbell Step-Up Lunge | `candidate_merge` | `rejected` | - | - | Dumbbell Step-Up Lunge is a distinct dumbbell-loaded variation with different muscle group focus than generic Step-Up. |
| `2802` | Twisted Leg Raise | `candidate_merge` | `rejected` | - | - | Supine floor leg raise with hip twist differs substantially from vertical Hanging Leg Raise. |
| `3011` | Incline Scapula Push Up | `candidate_merge` | `rejected` | - | - | Incline Scapula Push-Up isolates scapular protraction and retraction on an incline rather than performing a standard full-range Push-Up (core 18). |
| `3017` | Barbell Pendlay Row | `candidate_merge` | `merged` | 65 | Pendlay Row | Barbell Pendlay Row is the exact same exercise and barbell equipment as Pendlay Row (core 65). |
| `3021` | Scapula Push-Up | `candidate_merge` | `rejected` | - | - | Scapula Push-Up isolates scapular protraction and retraction with locked elbows, unlike standard Push-Up (core 18) or Weighted Push-Up (core 129). |
| `3142` | Smith Sumo Squat | `candidate_merge` | `rejected` | - | - | Smith Sumo Squat uses a wide, externally rotated stance emphasizing glutes and adductors, distinct from the standard-stance Smith Machine Squat (core 138). |
| `3145` | Push-Up Plus | `candidate_merge` | `rejected` | - | - | Push-Up Plus adds an explicit scapular protraction phase at lockout to train the serratus anterior, making it distinct from a standard Push-Up (core 18) and Weighted Push-Up (core 129). |
| `3193` | Glute-Ham Raise | `exact_match` | `merged` | 94 | Glute Ham Raise | Exact match to core Glute Ham Raise (core_id 94) with identical equipment and muscle group. |
| `3195` | Lever Lying Two-One Leg Curl | `candidate_merge` | `rejected` | - | - | Two-up one-down eccentric leg curl differs from standard bilateral Lying Leg Curl (core_id 145). |
| `3211` | Kneeling Push-Up | `candidate_merge` | `rejected` | - | - | Kneeling Push-Up is a regressed variation from the knees, distinct from standard Push-Up (core_id 18). |
| `3216` | Chest Tap Push-Up | `candidate_merge` | `rejected` | - | - | Chest Tap Push-Up adds an alternating single-arm chest tap, differing from standard Push-Up (core_id 18). |
| `3217` | Modified Hindu Push-Up | `candidate_merge` | `rejected` | - | - | Modified Hindu Push-Up uses a pike-to-scoop trajectory distinct from standard Push-Up (core_id 18). |
| `3234` | Hyght Dumbbell Fly | `candidate_merge` | `rejected_collision` | - | - | Core ID 47 already matched by external_id=0308; kept as extended. |
| `3237` | Landmine Lateral Raise | `candidate_merge` | `rejected` | - | - | Different equipment and resistance curve (landmine barbell) compared to standard dumbbell Lateral Raises (21). |
| `3281` | Smith Full Squat | `candidate_merge` | `rejected_collision` | - | - | Core ID 138 already matched by external_id=0770; kept as extended. |
| `3286` | Weighted Muscle Up | `candidate_merge` | `rejected` | - | - | Weighted Muscle-Up is a vertical pull-to-dip transition, completely distinct from Weighted Push-Up (129). |
| `3293` | Archer Pull Up | `candidate_merge` | `rejected` | - | - | Archer Pull-Up is an asymmetrical unilateral variation, distinct from standard bilateral Pull-Up (24). |
| `3294` | Archer Push Up | `candidate_merge` | `rejected` | - | - | Archer Push-Up is a unilateral shifting push-up variation, distinct from standard Push-Up (18) and Weighted Push-Up (129). |
| `3327` | Full Planche Push-Up | `candidate_merge` | `rejected` | - | - | Full Planche Push-Up is an advanced unsupported calisthenics movement with feet off the ground, distinct from a standard Push-Up (18). |
| `3418` | L-Pull-Up | `candidate_merge` | `rejected` | - | - | L-Pull-Up requires holding the legs horizontally in an L-sit throughout the pull-up, making it a distinct variation from a standard Pull-Up (24). |
| `3541` | Dumbbell Incline Y-Raise | `candidate_merge` | `rejected` | - | - | Dumbbell Incline Y-Raise is performed chest-supported on a 45-degree incline bench, whereas core Y-Raise (166) is a generic standing variation in a different muscle group. |
| `3544` | Bodyweight Incline Side Plank | `candidate_merge` | `rejected` | - | - | Bodyweight Incline Side Plank uses an elevated upper-body support at an incline angle, making it distinct from the flat-floor Side Plank (131). |
| `3545` | Dumbbell Incline Alternate Press | `candidate_merge` | `rejected` | - | - | Dumbbell Incline Alternate Press moves one arm at a time, introducing unilateral anti-rotation stabilization distinct from bilateral Incline Dumbbell Bench Press (17). |
| `3546` | Dumbbell Seated Alternate Shoulder | `candidate_merge` | `rejected` | - | - | Dumbbell Seated Alternate Shoulder presses one arm at a time, distinct from the bilateral Seated Dumbbell Shoulder Press (20). |
| `3547` | Dumbbell Seated Biceps Curl to Shoulder Press | `candidate_merge` | `rejected` | - | - | Combines a seated biceps curl with an overhead shoulder press, making it a distinct compound hybrid rather than Seated Dumbbell Shoulder Press (20). |
| `3560` | Dumbbell Standing Alternate Hammer Curl and Press | `candidate_merge` | `rejected` | - | - | Combines alternating hammer curls with overhead presses into a compound hybrid movement, unlike Dumbbell Hammer Curl (31). |
| `3562` | Barbell Glute Bridge Two Legs on Bench | `candidate_merge` | `rejected` | - | - | Performed with the upper back elevated on a bench (hip thrust setup), which differs from a floor-based Barbell Glute Bridge (148). |
| `3662` | Pike-To-Cobra Push-Up | `candidate_merge` | `rejected` | - | - | Dynamic pike-to-cobra push-up flow involves full spinal and shoulder mobility transitions, distinct from a standard Push-Up (18). |
| `3758` | Lever Standing Chest Press | `candidate_merge` | `rejected` | - | - | Standing leverage chest press differs in posture, core stabilization demand, and setup from the standard seated Machine Chest Press (core_id 50). |
| `3785` | Incline Push-Up (On Box) | `candidate_merge` | `rejected` | - | - | Incline Push-Up (On Box) changes the torso angle, relative load, and pectoral emphasis compared to the standard flat Push-Up (core_id 18). |
