# URL Safety Benchmark & Real-World False-Positive Report

- **Generated at:** `2026-12-07T12:59:17+07:00`
- **Runtime:** `454.1 ms`
- **Live Safe Browsing Mode:** `LIVE_OK`
- **Real-World Corpora:** `dev_001_100.json` (`52` links) + `drl_database.db` (`109` links across `131` events; `120` distinct URLs)

---

## Executive Summary

| Suite | Result | What It Measures |
| :--- | :---: | :--- |
| **1. Adversarial Traps (Tier 1 + 2A)** | **25 / 25 PASS** | Blocks `javascript:`/IPs/punycode/ports/`.apk`/SSRF/malicious redirects while allowing real links |
| **2. Live Google Safe Browsing (Tier 2B)** | **5 / 5 PASS** (`LIVE_OK`) | Verifies `SAFE_BROWSING_API_KEY` detects official test phishing/malware/unwanted URLs & passes clean HCMUS/Forms URLs |
| **3. Real-World False-Block Rate (Tier 1)** | **0 / 161 (`0.0%`)** | Legitimate `dev_001_100.json` + DB links wrongly blocked by Tier 1 rules |
| **4. Real-World Threat Matches (Tier 2B)** | **0 / 161** | Real campus/DB links flagged by Google Safe Browsing (`sb_live=True`) |

---

## 1. Live Google Safe Browsing Smoke Test (Official Harmless Test URLs)

| Check | URL | Expected | Actual | Status |
| :--- | :--- | :--- | :--- | :---: |
| `gsb_test_phishing` | `http://testsafebrowsing.appspot.com/s/phishing.html` | `is_safe=False (SOCIAL_ENGINEERING)` | `is_safe=False (unsafe:safe_browsing (SOCIAL_ENGINEERING))` | **PASS** |
| `gsb_test_malware` | `http://testsafebrowsing.appspot.com/s/malware.html` | `is_safe=False (MALWARE)` | `is_safe=False (unsafe:safe_browsing (MALWARE))` | **PASS** |
| `gsb_test_unwanted` | `http://testsafebrowsing.appspot.com/s/unwanted.html` | `is_safe=False (UNWANTED_SOFTWARE)` | `is_safe=False (unsafe:safe_browsing (UNWANTED_SOFTWARE))` | **PASS** |
| `gsb_clean_hcmus` | `https://hcmus.edu.vn/` | `is_safe=True (ok:safe_browsing_clean)` | `is_safe=True (ok:safe_browsing_clean)` | **PASS** |
| `gsb_clean_forms_gle` | `https://forms.gle/` | `is_safe=True (ok:safe_browsing_clean)` | `is_safe=True (ok:safe_browsing_clean)` | **PASS** |

---

## 2. Tier 2C Domain Trust Breakdown on Real Event Links

| Tier 2C UI Trust Tier | Link Occurrences | Distinct URLs | UI Behavior |
| :--- | ---: | ---: | :--- |
| `trusted` (`*.edu.vn`, `forms.gle`, `docs.google.com`, `forms.office.com`, `myaloha.vn`, etc.) | 74 | 58 | Green badge, single-click open |
| `shortener` (`bit.ly`, `tinyurl.com`, `link.hcmus.edu.vn`, `t.sab.edu.vn`, etc.) | 55 | 41 | Expanded in Tier 2A; amber `⚠` + confirmation dialog if unexpanded |
| `external` (Partner/third-party domains) | 32 | 21 | Amber `⚠ Đăng ký (<host>)` badge + confirmation dialog |

### Top Registration Domains Seen in Real Events

| Host | Count | Tier 2C Tier |
| :--- | ---: | :--- |
| `forms.gle` | 49 | `trusted` |
| `bit.ly` | 18 | `shortener` |
| `tinyurl.com` | 18 | `shortener` |
| `link.hcmus.edu.vn` | 17 | `shortener` |
| `www.fit.hcmus.edu.vn` | 8 | `trusted` |
| `1.org.vn` | 6 | `external` |
| `byvn.net` | 5 | `external` |
| `song-xanh-hcmus.vercel.app` | 5 | `external` |
| `link.uit.edu.vn` | 4 | `trusted` |
| `myaloha.vn` | 4 | `trusted` |
| `docs.google.com` | 4 | `trusted` |
| `global.cake.me` | 3 | `external` |

---

## 3. Flagged / Blocked Real-World URLs & Non-Trusted Domains Review

- **Tier 1 false blocks on real `registration_url`s:** `0`
- **Tier 2B Safe Browsing threat hits on real `registration_url`s:** `0`
- **Unsafe non-registration URLs skipped during raw extraction (`dev_001_100`):** `0`

### Real Events Receiving Tier 2C Amber Prompt (`shortener` / `external`: 87 links)

| Corpus | ID | Host | Tier | URL |
| :--- | :--- | :--- | :--- | :--- |
| `dev_001_100` | `sample_003` | `t.sab.edu.vn` | `shortener` | `https://t.sab.edu.vn/bcyt26_form` |
| `dev_001_100` | `sample_007` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/SummerSchool_FITHCMUS_Schedule2026` |
| `dev_001_100` | `sample_009` | `bit.ly` | `shortener` | `https://bit.ly/BLIT2026_DangKy` |
| `dev_001_100` | `sample_010` | `bit.ly` | `shortener` | `https://bit.ly/ITogether_2026` |
| `dev_001_100` | `sample_012` | `byvn.net` | `external` | `https://byvn.net/Nm7W` |
| `dev_001_100` | `sample_014` | `bit.ly` | `shortener` | `https://bit.ly/Hienmauthang10` |
| `dev_001_100` | `sample_015` | `bit.ly` | `shortener` | `https://bit.ly/DangKy_VongOnline01` |
| `dev_001_100` | `sample_016` | `short.com.vn` | `external` | `https://short.com.vn/nJUJ` |
| `dev_001_100` | `sample_019` | `1.org.vn` | `external` | `https://1.org.vn/dkchuyende1` |
| `dev_001_100` | `sample_020` | `canhan.tamnhinxuyentheky.com` | `external` | `https://canhan.tamnhinxuyentheky.com` |
| `dev_001_100` | `sample_021` | `song-xanh-hcmus.vercel.app` | `external` | `https://song-xanh-hcmus.vercel.app/` |
| `dev_001_100` | `sample_023` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/HTCV-18-11` |
| `dev_001_100` | `sample_028` | `byvn.net` | `external` | `https://byvn.net/AtNx` |
| `dev_001_100` | `sample_035` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/HTCV-18-11` |
| `dev_001_100` | `sample_043` | `song-xanh-hcmus.vercel.app` | `external` | `https://song-xanh-hcmus.vercel.app/` |
| `dev_001_100` | `sample_048` | `bit.ly` | `shortener` | `https://bit.ly/BLIT2026_DangKy` |
| `dev_001_100` | `sample_052` | `bit.ly` | `shortener` | `https://bit.ly/SMQN2026_DangKy` |
| `dev_001_100` | `sample_056` | `song-xanh-hcmus.vercel.app` | `external` | `https://song-xanh-hcmus.vercel.app/` |
| `dev_001_100` | `sample_061` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/talkshowIYF080826-submit` |
| `dev_001_100` | `sample_062` | `song-xanh-hcmus.vercel.app` | `external` | `https://song-xanh-hcmus.vercel.app/` |
| `dev_001_100` | `sample_068` | `tinyurl.com` | `shortener` | `https://tinyurl.com/TNXTK13` |
| `dev_001_100` | `sample_070` | `tinyurl.com` | `shortener` | `https://tinyurl.com/dangkyllct2026` |
| `dev_001_100` | `sample_071` | `tinyurl.com` | `shortener` | `https://tinyurl.com/LPPNCKH2026` |
| `dev_001_100` | `sample_074` | `global.cake.me` | `external` | `https://global.cake.me/mtm26-training-2-cake-x-biotech-hcmus` |
| `dev_001_100` | `sample_077` | `bit.ly` | `shortener` | `https://bit.ly/CamNang-PhongChongLuaDaoOnline` |
| `dev_001_100` | `sample_080` | `1.org.vn` | `external` | `https://1.org.vn/dkchuyende1` |
| `dev_001_100` | `sample_081` | `forms.cloud.microsoft` | `external` | `https://forms.cloud.microsoft/r/wWQei8F7hm` |
| `dev_001_100` | `sample_089` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/Proposal_Seminar_24072026` |
| `dev_001_100` | `sample_090` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/DangkySeminarPhDatNTU` |
| `dev_001_100` | `sample_091` | `warwick.ac.uk` | `external` | `https://warwick.ac.uk/fac/sci/dcs/people/long_tran-thanh/` |
| `drl_database.db` | `event_3` | `t.sab.edu.vn` | `shortener` | `https://t.sab.edu.vn/bcyt26_form` |
| `drl_database.db` | `event_7` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/SummerSchool_FITHCMUS_2026_dangki` |
| `drl_database.db` | `event_8` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/Dangky_Seminar29062026` |
| `drl_database.db` | `event_9` | `bit.ly` | `shortener` | `https://bit.ly/BLIT2026_DangKy` |
| `drl_database.db` | `event_10` | `bit.ly` | `shortener` | `https://bit.ly/ITogether_2026` |
| `drl_database.db` | `event_12` | `byvn.net` | `external` | `https://byvn.net/Nm7W` |
| `drl_database.db` | `event_14` | `bit.ly` | `shortener` | `https://bit.ly/Hienmauthang10` |
| `drl_database.db` | `event_15` | `bit.ly` | `shortener` | `https://bit.ly/DangKy_VongOnline01` |
| `drl_database.db` | `event_16` | `short.com.vn` | `external` | `https://short.com.vn/nJUJ` |
| `drl_database.db` | `event_18` | `song-xanh-hcmus.vercel.app` | `external` | `https://song-xanh-hcmus.vercel.app/` |
| `drl_database.db` | `event_20` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/HTCV-18-11` |
| `drl_database.db` | `event_22` | `byvn.net` | `external` | `https://byvn.net/AtNx` |
| `drl_database.db` | `event_23` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/Dangky_Seminar_17112026` |
| `drl_database.db` | `event_24` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/Dangky_SeminarScholarship_SNU_2026` |
| `drl_database.db` | `event_28` | `bit.ly` | `shortener` | `https://bit.ly/SMQN2026_DangKy` |
| `drl_database.db` | `event_31` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/talkshowIYF080826-submit` |
| `drl_database.db` | `event_34` | `tinyurl.com` | `shortener` | `https://tinyurl.com/TNXTK13` |
| `drl_database.db` | `event_35` | `tinyurl.com` | `shortener` | `https://tinyurl.com/dangkyllct2026` |
| `drl_database.db` | `event_36` | `tinyurl.com` | `shortener` | `https://tinyurl.com/LPPNCKH2026` |
| `drl_database.db` | `event_37` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/DangkySeminarBMCNTT08072026` |
| `drl_database.db` | `event_38` | `global.cake.me` | `external` | `https://global.cake.me/mtm26-training-2-cake-x-biotech-hcmus` |
| `drl_database.db` | `event_40` | `byvn.net` | `external` | `https://byvn.net/JQjG` |
| `drl_database.db` | `event_42` | `1.org.vn` | `external` | `https://1.org.vn/dkchuyende1` |
| `drl_database.db` | `event_43` | `forms.cloud.microsoft` | `external` | `https://forms.cloud.microsoft/r/wWQei8F7hm` |
| `drl_database.db` | `event_46` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/dangky_HNKH_ICT_2026` |
| `drl_database.db` | `event_47` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/Dangky_Seminar_24072026` |
| `drl_database.db` | `event_48` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/DangkySeminarPhDatNTU` |
| `drl_database.db` | `event_49` | `link.hcmus.edu.vn` | `shortener` | `https://link.hcmus.edu.vn/DangkyMinicourse17-20102025` |
| `drl_database.db` | `event_53` | `padlet.com` | `external` | `https://padlet.com/` |
| `drl_database.db` | `event_57` | `1.org.vn` | `external` | `https://1.org.vn/CLBS-UngTuyenTVTT` |
| `drl_database.db` | `event_58` | `tinyurl.com` | `shortener` | `https://tinyurl.com/LUNIX2026-LINKDANGKY` |
| `drl_database.db` | `event_59` | `bit.ly` | `shortener` | `https://bit.ly/HTTN26_Chang2` |
| `drl_database.db` | `event_62` | `bit.ly` | `shortener` | `https://bit.ly/dangkycuocthisangtaotrequocgia2026` |
| `drl_database.db` | `event_64` | `bit.ly` | `shortener` | `https://bit.ly/4A346gf` |
| `drl_database.db` | `event_70` | `vnutour.suctremmt.com` | `external` | `https://vnutour.suctremmt.com` |
| `drl_database.db` | `event_75` | `tinyurl.com` | `shortener` | `https://tinyurl.com/htdlhgx2026` |
| `drl_database.db` | `event_78` | `1.org.vn` | `external` | `https://1.org.vn/tuyenchiensi-mhx2026` |
| `drl_database.db` | `event_79` | `bit.ly` | `shortener` | `https://bit.ly/DangKy_VongOnline02` |
| `drl_database.db` | `event_80` | `bit.ly` | `shortener` | `https://bit.ly/dang-ky-outrspace-10` |
| `drl_database.db` | `event_81` | `tinyurl.com` | `shortener` | `https://tinyurl.com/thestage2026` |
| `drl_database.db` | `event_83` | `tinyurl.com` | `shortener` | `https://tinyurl.com/TOEICT6` |
| `drl_database.db` | `event_87` | `tinyurl.com` | `shortener` | `https://tinyurl.com/DangkyLOCXANH2026` |
| `drl_database.db` | `event_90` | `vnshort.com` | `external` | `https://vnshort.com/uvnS` |
| `drl_database.db` | `event_91` | `bit.ly` | `shortener` | `http://bit.ly/4wF2mrH` |
| `drl_database.db` | `event_92` | `tinyurl.com` | `shortener` | `https://tinyurl.com/dangkyvong1MicroBioNv26` |
| `drl_database.db` | `event_93` | `tinyurl.com` | `shortener` | `https://tinyurl.com/BIOCOMPANION` |
| `drl_database.db` | `event_94` | `global.cake.me` | `external` | `https://global.cake.me/iqc-2026-webinar-registration-hcmus` |
| `drl_database.db` | `event_96` | `1.org.vn` | `external` | `https://1.org.vn/dkiht` |
| `drl_database.db` | `event_102` | `q.me-qr.com` | `external` | `https://q.me-qr.com/v2ct42rr` |
| `drl_database.db` | `event_109` | `tinyurl.com` | `shortener` | `https://tinyurl.com/DK-VRArtxWorkshop-NHVH2026` |
| `drl_database.db` | `event_111` | `tinyurl.com` | `shortener` | `https://tinyurl.com/WSKinhTeTuanHoan` |
| `drl_database.db` | `event_113` | `go.sabies.vn` | `external` | `https://go.sabies.vn/lis26_cket` |
| `drl_database.db` | `event_118` | `go.sabies.vn` | `external` | `https://go.sabies.vn/tnv_amd_2026` |
| `drl_database.db` | `event_120` | `tinyurl.com` | `shortener` | `https://tinyurl.com/bieumauDK` |
| `drl_database.db` | `event_124` | `tinyurl.com` | `shortener` | `https://tinyurl.com/LUNIX2026-DieuleTetris` |
| `drl_database.db` | `event_127` | `vtv.vn` | `external` | `https://vtv.vn/dau-tu-vao-ky-nang-con-nguoi-giup-gioi-tre-nang-cao-loi-the-canh-tranh-thoi-ai-100260720214129359.htm` |
| `drl_database.db` | `event_128` | `tinyurl.com` | `shortener` | `https://tinyurl.com/BD-Tiepbuoctruyenthong2026` |

---

## 4. Adversarial Trap Details (`25/25 PASS`)

| Check | Expected | Actual | Status |
| :--- | :--- | :--- | :---: |
| `tier1_legit_forms_gle` | `is_safe=True` | `is_safe=True` | **PASS** |
| `tier1_legit_docs_forms` | `is_safe=True` | `is_safe=True` | **PASS** |
| `tier1_legit_hcmus` | `is_safe=True` | `is_safe=True` | **PASS** |
| `tier1_legit_cake` | `is_safe=True` | `is_safe=True` | **PASS** |
| `tier1_legit_pdf` | `is_safe=True` | `is_safe=True` | **PASS** |
| `tier1_trap_javascript_scheme` | `blocked (unsafe:scheme)` | `is_safe=False (unsafe:scheme (javascript))` | **PASS** |
| `tier1_trap_data_scheme` | `blocked (unsafe:scheme)` | `is_safe=False (unsafe:scheme (data))` | **PASS** |
| `tier1_trap_file_scheme` | `blocked (unsafe:scheme)` | `is_safe=False (unsafe:scheme (file))` | **PASS** |
| `tier1_trap_userinfo_spoof` | `blocked (unsafe:userinfo_in_url)` | `is_safe=False (unsafe:userinfo_in_url)` | **PASS** |
| `tier1_trap_raw_ipv4` | `blocked (unsafe:raw_ip_host)` | `is_safe=False (unsafe:raw_ip_host)` | **PASS** |
| `tier1_trap_ipv6_loopback` | `blocked (unsafe:raw_ip_host)` | `is_safe=False (unsafe:raw_ip_host)` | **PASS** |
| `tier1_trap_decimal_ip` | `blocked (unsafe:raw_ip_host)` | `is_safe=False (unsafe:raw_ip_host)` | **PASS** |
| `tier1_trap_hex_ip` | `blocked (unsafe:raw_ip_host)` | `is_safe=False (unsafe:raw_ip_host)` | **PASS** |
| `tier1_trap_metadata_host` | `blocked (unsafe:local_or_internal_host)` | `is_safe=False (unsafe:local_or_internal_host)` | **PASS** |
| `tier1_trap_punycode_homograph` | `blocked (unsafe:idn_or_punycode_host)` | `is_safe=False (unsafe:idn_or_punycode_host)` | **PASS** |
| `tier1_trap_cyrillic_homograph` | `blocked (unsafe:idn_or_punycode_host)` | `is_safe=False (unsafe:idn_or_punycode_host)` | **PASS** |
| `tier1_trap_non_standard_port` | `blocked (unsafe:non_standard_port)` | `is_safe=False (unsafe:non_standard_port (8443))` | **PASS** |
| `tier1_trap_apk_ext` | `blocked (unsafe:dangerous_file_extension)` | `is_safe=False (unsafe:dangerous_file_extension (.apk))` | **PASS** |
| `tier1_trap_docm_ext` | `blocked (unsafe:dangerous_file_extension)` | `is_safe=False (unsafe:dangerous_file_extension (.docm))` | **PASS** |
| `tier1_trap_pct_encoded_msi` | `blocked (unsafe:dangerous_file_extension)` | `is_safe=False (unsafe:dangerous_file_extension (.msi))` | **PASS** |
| `tier1_trap_fb_redirect_wrapped_apk` | `None` | `None` | **PASS** |
| `tier2a_shortener_expands_clean_target` | `https://forms.gle/RealForm` | `True -> https://forms.gle/RealForm` | **PASS** |
| `tier2a_trap_shortener_to_apk` | `blocked (redirect to .apk)` | `is_safe=False (unsafe:redirect_target:unsafe:dangerous_file_extension (.apk))` | **PASS** |
| `tier2a_trap_extensionless_content_disposition_apk` | `blocked (Content-Disposition .apk)` | `is_safe=False (unsafe:dangerous_content_disposition (.apk))` | **PASS** |
| `tier1_ssrf_metadata_ip_blocked` | `blocked (unsafe:ssrf_non_public_ip)` | `is_safe=False (unsafe:ssrf_non_public_ip)` | **PASS** |
