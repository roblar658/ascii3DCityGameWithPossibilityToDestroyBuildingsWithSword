# 3D Natt-ASCII Storby v2 — 1 024 bygninger, 120+ folk, interiører, HP, sverd & 10x Super Virvelangrep

Et rent Python 3-prosjekt (kun standardbiblioteket + `tkinter`) der **alt** er rendret i ren 7-bits ASCII i mørk nattmodus: en storby på **32 × 32 = 1 024 unike 3D-bygninger**, **120+ innbyggere**, 3D-interiører med flere etasjer i alle bygninger, **HP-system**, blankt **3D ASCII-sverd** — og nå et **10x Super Sverd-virvelangrep** som raserer alle bygningene rundt deg til 3D-ruiner som du ikke lenger kan gå inn i!

## Bilder

<img width="959" height="560" alt="image" src="https://github.com/user-attachments/assets/17753aee-8aa8-4641-916a-57b8db91d9ae" />
<img width="959" height="551" alt="image" src="https://github.com/user-attachments/assets/a2ff0c40-47b3-4c30-96ce-71f3f65e6748" />
<img width="959" height="554" alt="image" src="https://github.com/user-attachments/assets/607cbe50-0370-4e37-b825-33498c70f6d8" />
<img width="959" height="551" alt="image" src="https://github.com/user-attachments/assets/8444aafe-ada9-48c1-9dd9-48e42b6d6794" />
<img width="959" height="563" alt="image" src="https://github.com/user-attachments/assets/213c510c-521b-4a1b-8651-3705b2228691" />
<img width="959" height="552" alt="image" src="https://github.com/user-attachments/assets/962a2a22-d654-4320-9c24-8861476b84bf" />


## Nytt i v2: 10x Super Sverd-virvelangrep (`X` / `V` / Høyreklikk)

* **10x kjempesverd i 3D ASCII:** Trykk `X`, `V` eller høyre museklikk for å utløse super-virvelangrepet. Sverdet vokser til **10 ganger vanlig størrelse (13,8 meter langt blad!)** med lysende 360°-virvelbuer, tre fulle rotasjoner og regn av gnister.
* **Raserer alle bygningene rundt:** Alle intakte bygninger innenfor 10x-sverdets rekkevidde (~16,5 m fra fasaden — typisk 3 til 6 nabobygninger rundt deg på én gang) kollapser med flygende 3D-murstein og sømløs bakgrunns-oppdatering til **3D ASCII-ruinhauger** med knekte murer og ulmende glør.
* **Kan ikke gå inn i raserte bygninger:** Når en bygning er rasert, blokkeres inngangen av ruiner og `G`/`E` nekter inngang med tydelig ASCII-melding (`RUIN: <Adresse> er rasert - kan ikke gaa inn`). Utløser du virvelangrepet **inne i** en bygning, sprenges bygningen innenfra, du kastes ut på gaten og kan ikke gå inn igjen.
* **Bykart & kollisjon oppdateres dynamisk:** Raserte bygninger vises som `..` på ASCII-kartet (`M`) med teller `Rasert: N/1024`, og du kan klatre/hoppe opp på ruinhaugene. Trykk `R` for å gjenoppbygge hele byen.

## Kjøring

Pakk ut `ascii_metropolis-v2.zip` og kjør fra mappen `ascii_metropolis`:

```bash
python3 main.py
```

På Windows PowerShell:

```powershell
.\run.ps1
```

Valgfrie flagg:
* Enda mindre skrift og høyere detaljnivå: `python3 main.py --font-size 2 --rows 200`
* Annet by-seed: `python3 main.py --seed 9999`

## Kontroller

| Tast | Handling |
| :--- | :--- |
| `W` `A` `S` `D` / piltaster | Gå fritt i hele storbyen og inne i bygningene |
| `Mellomrom` (`Space`) | Hopp |
| `Shift` | Løp |
| `F` / `J` / Venstreklikk | Vanlig sverdhogg |
| **`X` / `V` / Høyreklikk** | **10x Super Sverd-virvelangrep (raserer alle bygningene rundt!)** |
| `E` / `Enter` | Snakk med nærmeste person (20 predefinerte setninger i ASCII-snakkeboble) |
| `G` | Gå inn i intakt bygning / opp eller ned trapper / ut på gaten |
| `Q` | Snu kameraretningen langs gaten |
| `M` | Vis / skjul rent ASCII-bykart (`@@`=Du, `##`=Bygg, `..`=Ruin, `o`=Folk) |
| `+` / `-` / `0` | Juster mikroskopisk skriftstørrelse (`2 px` – `12 px`) |
| `R` / `Esc` | Gjenoppbygg alle 1 024 bygninger + full HP / avslutt |
