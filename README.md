# RB Movie Cut Editor

Nijer / original video edit korar clean desktop editor. Dark navy + gold UI.
Eta copyright-bypass tool na — ekhane voice/music removal, mirror/flip trick,
freeze loop, trial ba license kichui nai.

## Ki ki ache

- **Tabs:** Video Maker (1920×1080), SHORTS (1080×1920),
  MOVIE CUT (original size thakbe)
- **Choose Video** — file er duration / resolution / format dekhabe
- **Preview** — timeline slider narale real frame dekhabe
- **Manual crop** — gold frame drag kore move, corner drag kore resize
- **Crop Fit:** Fit — no stretch (black bar) / Fill (frame vore jabe)
- **Audio:** Keep original / Mute
- **Trim** start/end seconds (blank = full video)
- **Insert personal video** — tomar clip, tar sound shoho, jekono second e
  splice hobe
- **Colour Grading:** Brightness, Contrast, Saturation, Gamma, Hue,
  Temperature, Tint + Reset colours
- **RENDER** — progress % shoho, render er majhe CANCEL kora jabe.
  Output MP4 hobe: `<name>_edited.mp4` (overwrite hobe na, suffix ashbe)

## Use korar niyom

1. EXE khulo (ffmpeg/ffprobe EXE er vitorei bundle kora ache).
2. Upor theke mode select koro — Video Maker / SHORTS / MOVIE CUT.
3. **Choose Video** diye tomar video select koro, Output Folder check koro.
4. Timeline slider diye preview dekho. MANUAL crop thakle gold frame ta
   drag kore crop set koro.
5. Dorkar hole colour slider, trim, audio, personal clip insert set koro.
6. Boro gold **RENDER** button e click koro. Done hole file er path dekhabe.

## Developer note

- Python 3.12 + Tkinter (stdlib only), media kaj ffmpeg/ffprobe diye.
- Source theke chalate: `python rb_movie_cut_editor.py`
  (PC te ffmpeg + ffprobe PATH e thakte hobe, ba script er pashe rakhte hobe)
- Test: `python rb_movie_cut_editor.py --selftest`
- Windows EXE build: GitHub Actions workflow
  `.github/workflows/build-exe.yml` — artifact `RB_Movie_Cut_Editor_EXE`.
