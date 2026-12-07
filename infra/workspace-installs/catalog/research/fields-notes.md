# Per-field bundles: recommendations (researched 2026-12-06)

Catalogue: `fields.yaml` (136 entries; 31 marked `verified: false`). Versions come from live package indexes
fetched today (conda-forge and bioconda channeldata, PyPI JSON, Docker Hub tags, npm, Ubuntu noble archive),
plus vendor pages for licences. GitHub's API was blocked and the WebFetch quota ran out partway through, so a
few vendor pages were read through search results only. Those entries are marked unverified.

## How the install methods should behave (assumptions for `agora-install`)
- **pixi**: one shared env per bundle at `/opt/agora/pixi/<bundle>` (conda-forge + bioconda). The script puts its `bin/`
  on PATH via `/etc/profile.d/agora-<bundle>.sh` and registers it as a JupyterHub kernel. The `check` commands assume this.
- **uv-pip**: a venv per bundle at `/opt/agora/venvs/<bundle>` (the PyTorch-heavy AI tools share one venv per field).
- **docker**: pin the exact tag (Docker Hub was checked today) and record the image digest in the audit log at pull time.
  No upstream publishes sha256 values for its images, so `sha256: null`.
- **script** (elan, juliaup, rocq/opam, PostHog): download to a file, log its sha256, then run it. Never pipe straight into sh.
- **manual**: the script only prints instructions and may prepare dependencies. It must never accept a licence,
  register an account, request weights or place a licence key for the group. Entries: alphafold3, orca-qc, fsl,
  freesurfer, gurobi, mosek, deepseek-prover-v2, goedel-prover-v2, lean-copilot, flux-models, tldraw, kasm-workspaces,
  screaming-frog, transkribus, plus qualcoder, jasp, escriptorium, voyant-server and omeka-s, which stay manual until a release is pinned.
- Upstream apt in noble is often 1-3 years old (snakemake 7.32, psi4 1.3.2, gromacs 2023, R 4.3.3, Blender 4.0). That is why
  most science tools use conda-forge or bioconda.

## Recommended bundles

**biology**: `nextflow`, `nf-core-tools`, `snakemake`, `bio-core-cli`, `bio-qc`, `python-bio`, `bioconductor`, `gatk4`,
`pymol-open-source`. Optional **bio-ai** (needs a GPU): `boltz`, `chai-lab`, `colabfold`, `esm`, and `alphafold3` (manual).
- Nextflow, nf-core and Snakemake are the two workflow worlds; most groups use one, so offer both.
- bioconda builds are current (samtools 1.25, while apt has 1.19).
- Boltz-2 (MIT) and Chai-1 (Apache-2.0) are the AlphaFold3-class models a group can use commercially. AF3 weights are non-commercial and must be requested by each person.

**chemistry**: `rdkit`, `openmm`, `gromacs`, `xtb-crest`, `psi4`, `ase-pymatgen`, `openbabel`, `cp2k`, `quantum-espresso`.
Optional **chem-ai**: `mace`, `chemprop`. Manual: `orca-qc`.
- Everything is on conda-forge, and one env covers it all. LAMMPS (`lammps`) is for materials groups.

**physics**: `root-cern`, `hep-python`, `geant4`, `quantum-computing`, `fenicsx`, `paraview`.
**astronomy**: `astropy-stack`, `casa`, `ds9`, `astro-catalog-tools`.
- CASA wheels only cover specific Python versions, so check them before choosing the venv's Python.

**earth-climate**: `gdal`, `pangeo-core`, `cdo-nco`, `postgis`, `qgis-desktop` (in webtop), `qgis-server`, `geoserver`,
`earthengine-api`. Optional **climate-ai**: `earth2studio`, `aurora`.
- QGIS LTR is 3.44 and stable is 4.4. Noble's own 3.34 is outdated.
- WRF is not included: it is a source build that needs careful setup per case. Treat it as an on-request item.

**math**, split into three small bundles:
- *math-formal*: `lean4-elan` (Mathlib is added per project), `lean-interact`, `rocq`, `isabelle`, `smt-solvers`.
  AI add-ons: `lean-copilot`, `goedel-prover-v2` (Apache-2.0), `deepseek-prover-v2` (DeepSeek licence). lean-dojo has had no
  release since 2025-06, so prefer LeanInteract.
- *math-cas*: `sagemath` (conda-forge `sage` 10.10 is now the official route), `cas-classic`, `macaulay2`, `octave`, `julia`.
- *math-opt*: `open-optimization` (SCIP has been Apache-2.0 since 8.0.3 and is now 10.1.0; HiGHS; OR-Tools). Manual: `gurobi`, `mosek`.

**stats-social**: `r-cran-r2u`, `rstudio-server` (or jupyter-rsession-proxy inside JupyterHub), `stan-pymc`, `nlp-text`,
`jspsych-jatos`, `taguette`, `limesurvey`, `pandoc-quarto`, `whisper-transcription`. GUI extras: `psychopy`, `jasp`, `qualcoder`.
- r2u turns CRAN packages into apt binaries, so tidyverse, brms and lavaan install in seconds instead of compiling.
- For online experiments use jsPsych + JATOS. PsychoPy on a server is only good for building and exporting experiments, not for timed runs.

**humanities**: `tesseract`, `ocrmypdf`, `kraken-ocr`, `escriptorium`, `whisper-transcription`, `nlp-text`, `tei-tooling`,
`voyant-server`, `omeka-s`, `pandoc-quarto`, `qgis-desktop` (spatial humanities).
- Kraken plus eScriptorium is the self-hosted alternative to Transkribus (SaaS, where data goes to READ-COOP).

**medicine**: `orthanc`, `ohif-viewer`, `medimg-python`, `monai`, `totalsegmentator`, `3d-slicer` (in webtop), `itk-snap`.
Manual: `fsl`, `freesurfer`.
- **Regulated-data caveat (show on install):** Agora does not certify HIPAA, PHIPA, PIPEDA-health or GDPR compliance, and
  it does not sign BAAs. Identifiable patient data needs the group's own REB/IRB approval, data agreements and
  de-identification before upload. None of these tools is a cleared medical device.

**engineering**: `freecad`, `kicad`, `ngspice`, `openfoam`, `paraview`, `fem-solvers`, `code-aster`, `openmodelica`,
`ros2-jazzy`, `octave`. Optional **eng-ai**: `physicsnemo`.
- ROS 2 Jazzy is the LTS release for noble (to 2029) and pairs with Gazebo Harmonic. Keep DDS traffic on localhost by default.
- OpenFOAM comes in two lineages (openfoam.org v13 and ESI openfoam.com). Choose one per group.

**marketing**: `plausible-ce` or `umami` (light analytics) or `matomo` (full), `listmonk`, `mautic`, `activepieces`,
`metabase`, `ghost`, `growthbook`, `twenty-crm`, `mixpost` or `postiz`. Offer `posthog-hobby` only on large VPSs (4 vCPU/16 GB).
- AI copy tools: there is no good single-purpose self-hosted product. Use Postiz's built-in AI (bring your own key), n8n or
  Activepieces AI nodes, or the general AI bundle's local LLM. Avoid a dedicated "AI copywriter" SaaS by default.

**design**: `penpot`, `excalidraw`, `inkscape`, `gimp`, `krita`, `blender`, `darktable`, `scribus`, `media-cli`,
`kdenlive-audacity`. Optional **design-ai** (needs a GPU): `comfyui` or `invokeai`, plus `flux-models` (only the Apache klein 4B is preinstallable).

## GUI apps in the browser: recommendation
1. **Default: linuxserver.io Selkies images.** Use a single-app container per tool where one exists (blender 5.3.0,
   krita 5.3.5, inkscape 1.4.2, kicad 10.0.3, freecad, darktable, kdenlive, audacity). For everything else (QGIS, Scribus,
   3D Slicer, PsychoPy, JASP, TOPCAT, DS9) use one `webtop:ubuntu-kde` derived image with those apps installed.
   Selkies (WebRTC/websocket, MPL-2.0) is clearly smoother than VNC, and it can use the GPU for encoding.
   Requirements: `--shm-size=1gb`, HTTPS, and above all Agora's authenticated reverse proxy or the tailnet in front.
   These images have **no auth by default and passwordless sudo inside**, so port 3000/3001 must never be published.
2. **Lightweight option: `jupyter-remote-desktop-proxy`** (TigerVNC + XFCE inside JupyterHub). It reuses hub login and opens
   no new port. Good enough for occasional 2D GUIs (DS9, PsychoPy builder, JASP). Poor for Blender, video or 3D Slicer.
3. **Guacamole** (Apache-2.0) only when a group's own server already runs RDP/VNC desktops, or when it needs session
   recording or MFA in front of legacy desktops. Change guacadmin/guacadmin immediately.
4. **Kasm Workspaces: do not preinstall.** Community Edition is free only for non-commercial/nonprofit use and is capped at
   5 concurrent sessions. It is also heavy and duplicates Agora's proxy.
- xpra, xrdp and x2go are in noble apt but add a client or port. They are not recommended as the default.

## Licence warnings (what groups must hear before installing)
- **Non-commercial or academic only:** FSL (any use with financial return counts as commercial), ORCA (academic/personal;
  FACCTs licence for companies), AlphaFold 3 weights, ESM C 600M and ESM3-open, FLUX.2 [dev] and [klein] 9B, FLUX.1 [dev],
  some TotalSegmentator subtasks, MACE-OFF checkpoints, GraphCast weights inside Earth2Studio, Kasm CE.
- **Registration or keys the user must obtain personally:** AlphaFold 3, ORCA, FSL, FreeSurfer (license.txt),
  Gurobi/MOSEK academic, TotalSegmentator licensed tasks, gated Hugging Face models (ESM3, pyannote, FLUX dev),
  Google Earth Engine (Cloud project), and social-platform developer apps for Postiz/Mixpost.
- **Source-available, not open source:** n8n (Sustainable Use License: fine for a group's internal use, but Agora must not
  host it as a service for others without a deal) and tldraw (needs a production licence key or watermark; use Excalidraw).
- **AGPL (network copyleft):** Plausible, listmonk, Metabase, Twenty, Postiz, RStudio Server, JASP, some Orthanc plugins.
  Running them unmodified for a group is fine. If Agora modifies and serves them, it must publish source.
- **Open core:** PostHog, GrowthBook, Activepieces, Metabase, Twenty and Mixpost keep their enterprise/pro features under
  separate commercial licences. Only the open parts get installed.
- **Name clashes the script must guard against:** `orca` (conda-forge is the Plotly exporter, apt is the screen reader, and
  there is an agent tool of the same name; the quantum chemistry ORCA is manual only, called by absolute path) and `kraken`
  (apt/bioconda is the metagenomics classifier; the OCR tool comes from PyPI).
- **Off-site data:** the ColabFold/Boltz/Chai MSA-server options upload sequences. Earth Engine, Transkribus and the cloud AI
  features in QualCoder/Postiz send data to third parties. Default these off and warn the user.
- **Security defaults to set at install:** change default admin passwords (GeoServer, Guacamole, JATOS, Umami), replace
  secret keys (Penpot, Plausible), and disable telemetry where a flag exists (n8n, Metabase, Activepieces, Umami, Twenty,
  GrowthBook, comfy-cli; variable names marked "verify" in the YAML). ComfyUI and n8n run arbitrary code, so keep them behind auth.

## Gaps and unverified items
- 31 entries have `verified: false`, mostly install details for desktop or academic tools (Isabelle release name, Elmer PPA,
  OpenFOAM repo line, OHIF stable tag, Postiz tag, QualCoder/JASP/Voyant/Omeka/eScriptorium install, FreeSurfer noble package).
- Telemetry variable names for several web apps need confirming before they go into templates.
- Disk sizes are estimates. AlphaFold 3 and ColabFold databases (about 0.6-1 TB) need a separate data volume.
