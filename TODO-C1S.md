# TODO — Mobile NixOS `samsung-c1s` (Galaxy Note20 5G / Exynos 990)

> Première ébauche (5 déc. 2026). Branche : `samsung-c1s-kernel-7.2` — kernel mainline 7.2.15.
> Guide build/flash : `GUIDE-C1S.md` (boot.img §3A, toplevel live §3B, lab multi-DE §6).

## Vue d'ensemble

| # | Sujet | État actuel | Difficulté | Priorité |
|---|---|---|---|---|
| 1 | Appels avec audio | 🟢 **sortant validé bout en bout (05/12 soir)** : compose, sonnerie, décroché, voix descendante ET **montante** (micro), DTMF, haut-parleur, raccroche — cause racine des blobs x1s corrigée ; reste **appel entrant + CLIP** et test qualité sur appel long | ●●○○○ | P0 |
| 2 | Plasma Mobile sans crash | crash GPU (`AS_ACTIVE stuck`) | ●●●○○ | P1 |
| 3 | Glitchs graphiques | partiellement contourné (`noafbc`) | ●●●○○ | P1 |
| 4 | Mise en veille / conso | gouverneur `schedutil` seul, pas de suspend | ●●●●○ | P0 |
| 5 | Bascule 4G ↔ Wi-Fi | 🟢 forme simple validée (06-12 : wifi prioritaire, rmnet0 métrique 2000) ; forme propre (DNS par lien, bearer MM) en reste | ●●○○○ | — |
| 6 | 5G (NSA) | accroche LTE seulement | ●●●●○ | P1 |
| 7 | Caméra | rien (ISP FIMC-IS non mainline) | ●●●●● | P2 |
| 8 | Capteur de luminosité | rien, chip à identifier | ●●○○○ | P1 |
| 9 | Central inertiel | rien, chip à identifier | ●●○○○ | P1 |
| 10 | GPS / GNSS | rien, chip à identifier (BCM4775 probable, driver kernel prêt) | ●●●●○ | P2 |
| 11 | Hygiène doc (README.adoc périmé) | à réactualiser | ●○○○○ | — |
| 12 | **Rewrite `s5123-cpd` en Rust** (repo/projet séparé) | protocole gelé dans `modem/PROTOCOL.md` (golden vectors des traces réelles) ; le Python reste la référence jusqu'à la parité | ●●●○○ | après stabilisation |
| 13 | S-Pen (Wacom W9020, I2C) | aucun node ; fw `epen/w9020_c1.bin` dans le dump vendor | ●●○○○ | P1 |
| 14 | Bluetooth (BCM4375, UART) | rien ; les `.hcd` sont dans le dump vendor | ●●○○○ | P1 |
| 15 | NFC (NXP probable) | rien, chip à identifier | ●●●○○ | P2 |
| 16 | Empreinte ultrasonique | rien ; passe par TrustZone (QSEE) | ●●●●● | P2 |
| 17 | Vibreur / haptique | rien (MAX77705 sur PWM — fonctionne chez VibeOS/r8s) | ●○○○○ | P1 |
| 18 | Outils VibeOS (`vibeos-nix`) | packaging créé (backup forge.onyx.ovh), **non testé** ; spécialisation lab `c1s-de-lab.nix` prête mais non committée | ●●○○○ | — |
| 19 | MMS (envoi/réception) | rien — le bearer data marche (`rmnet0`), il manque `mmsd` + l'APN/MMSC Free | ●●○○○ | P2 |

---

## 1. Appels avec audio 🔴 P0 — 🟠 presque (05/12)

Validé à l'oreille et par les traces :
- **compose sortant** (payload `ipc_call_outgoing_data` corrigé :
  octet `unknown` initial, identity=0, prefix 0x00/0x11),
- **décroche/raccroche** (0x02/0x04 ANSWER et 0x02/0x03 RELEASE —
  ils étaient **inversés** depuis le début),
- **voix descendante** via le firmware calliope ABOX : flux keep-alive
  S32_LE → boot debugfs → doorbell modem (BAR0+0x70000) → `call` → la
  voix circule (peak-mètre RDMA8 + oreille humaine),
- **DTMF** (burst 0x02/0x07 — les menus vocaux réagissent),
- **haut-parleur** : `exynos-callaudiod` possède
  `org.mobian_project.CallAudio` (callaudiod de Calls évincé ; sans
  l'adresse du bus de session il ne l'obtenait jamais et chaque bouton
  D-Bus-activait callaudiod, qui SIGSEGV),
- **auto-PIN** (`/var/lib/s5123/sim-pin`) + **watchdog radio**
  (150 s sans inscription HOME/ROAMING → ré-inscription ; 120 s de plus →
  cold boot forcé du modem, qui reprend en ~10 s). Le trafic RSSI/NET
  d'un modem non inscrit ne compte plus comme vivacité (05/12 : il
  masquait l'état dégradé post-appel indéfiniment).

**Le micro montant est CORRIGÉ (05/12 soir).** La cause racine n'était
pas la route VTS→UAIF6→NSRC4→WDMA4 (elle était saine : vérifiée registre
par registre via le debugfs `regs`) mais les **blobs calliope eux-mêmes** :
l'ancien set (venu d'un arbre vendor **x1s**, version `54554b30`) relayait
les micros à 48 kHz dans la zone voix 32 kHz du modem sans conversion —
l'interlocuteur entendait un crépitement puis rien. Les blobs du vendor
**LineageOS c1s officiel** (version `54574230`, `firmware/abx/`) font
marcher l'uplink : validé en enregistrement/réécoute d'annonce sur la
messagerie 666. Diagnostics et preuves : `HANDOFF-C1S.md` §12 et
`modem/PROTOCOL.md` (annexe ABOX). Le peak-mètre `WDMA4` du kernel est
sans valeur sous firmware (voir annexe) ; la sonde fiable est le `peek`
des entités.

Validé de plus (06-12 midi) : **appel entrant** (ami : décroché, voix
descendante et montante — uplink parfait puis freeze… corrigé par le
réordonnancement « route ABOX avant SND 09:09 », commit 37f7b171 :
106 s d'uplink vivant en continu, zéro kick watchdog, les deux
directions tenues). Reste : **CLIP** (le numéro n'était PAS dans le
CALL_INCOMING de l'appel réel — 4 octets — et aucun CALL_LINE_ID n'est
arrivé : il manque l'IPC d'activation du report), un appel long pour
la qualité, et le **crépitement résiduel** pendant les pauses
descendantes (underruns internes du firmware — à polir, peut-être via
`call_effects=1` maintenant que l'ordre est sain). La
régression radio post-appel (retombée en `searching` ~1 min après chaque
appel ; compose sur radio dégradée → rejet immédiat cause `0x18`) est
contournée côté watchdog : seule une inscription HOME/ROAMING compte
désormais comme vivacité, le bavard RSSI/NET non enregistré n'esquive
plus l'escalade (cold boot auto ≤ ~4,5 min).

---

## 2. Plasma Mobile sans crash 🟠 P1

**Objectif** : session Plasma Mobile stable (spécialisation `plasma` du lab, sans reboot forcé).

**État actuel** : `plasma-mobile` (SDDM/KWin) provoque `GPU_SHAREABILITY_FAULT` /
`AS_ACTIVE bit stuck` sur Mali-G77 Panfrost → reboot obligatoire (documenté GUIDE §6).
Phosh et GNOME tournent.

**Pistes** :
1. Isoler dans une spécialisation lab (pas de flash : `switch-to-configuration`).
2. Distinguer KWin-GL vs Wayland : essayer `QT_QUICK_BACKEND=software` — si stable,
   le problème est purement Panfrost/GL.
3. Comparer avec ce qui marche : GTK4 GSK `ngl` OK → tester KWin avec AFBC désactivé
   + `PAN_MESA_DEBUG=noafbc` déjà global.
4. Capturer `dmesg` + devcoredump (`/sys/class/devcoredump`) au moment du crash.
5. Tester mesa-git en overlay si le bug est corrigé en amont.

**Critère** : 30 min de session Plasma (navigation, clavier virtuel, une app GL)
sans `AS_ACTIVE stuck`.

---

## 3. Glitchs graphiques 🟠 P1

**Objectif** : rendu propre (scroll, vidéos, transitions Phosh) sans artefacts.

**État actuel** : DECON0 handover KMS + CMA 256M + `PAN_MESA_DEBUG=noafbc` ont
supprimé les artefacts majeurs ; glitchs résiduels à caractériser
(flicker au handover ? tearing pendant scroll ? banding OLED ?).

**Pistes** :
1. Décrire précisément chaque glitch (reproductible ? au boot ? pendant le scroll ?).
2. Vérifier l'état du PSR (patch DECON) : actif ou non, essayer on/off.
3. `modetest` : vérifier les flips VSync ; comparer double vs triple buffering.
4. Vérifier le format de scanout (32-bit CMA) vs AFBC forcé par certaines apps.

**Critère** : lecture vidéo + scroll UI sans artefact visible pendant 10 min.

---

## 4. Mise en veille / consommation raisonnable 🔴 P0

**Objectif** : tenir une journée d'utilisation modérée ; idle écran éteint « raisonnable ».

**État actuel** : `schedutil` sur les 3 clusters (chaleur/batterie corrigés),
backlight OLED OK. Pas de system suspend ; conso idle inconnue.

**Pistes** :
0. **Reboot au réveil écran** (vu 06-12 11:31, panel/DSIM ou GPU) :
   activer ramoops/pstore (région réservée du stock + CONFIG_PSTORE)
   pour piéger la panique, sinon le crash ne laisse aucune trace.
1. **Mesurer d'abord** : `powertop -C 30` (rapport), état batterie via la jauge
   MAX77705 (`upower -d`) ; noter %/h écran off.
2. Suspend : vérifier `cat /sys/power/state` et tenter s2idle. Bloqueurs typiques
   à trier via `/sys/kernel/debug/suspend_stats` + `no_console_suspend` :
   `dwc3` (gadget USB), `brcmfmac` PCIe, panfrost, régulateurs restés on.
3. Runtime PM des gros consommateurs : Wi-Fi `iw dev wlan0 set power_save on`,
   vérifier cpuidle par cluster (`/sys/devices/system/cpu/cpu*/cpuidle/`).
4. Raccourcir le délai d'extinction de l'écran (settings Phosh + backlight).

**Critère** : idle écran éteint < ~2 %/h, et un `systemctl suspend` qui réveille
correctement (écran, tactile, réseau).

---

## 5. Bascule 4G ↔ Wi-Fi 🟢 simple (06-12) / forme propre en reste

**Objectif** : Wi-Fi prioritaire, 4G en fallback, bascule automatique dans les deux sens.

**État actuel** : **la forme simple est en place et validée** (06-12) :
le daemon pose la route par défaut de `rmnet0` avec une **métrique de
fallback (2000)** — le wifi (métrique NM 600) porte tout quand il est
là, la 4G reprend quand il disparaît. Le téléphone a gardé internet
pendant le cold boot automatique du modem (le « internet KO avec
wifi + 4G » du 06-12 11:01 venait de l'ancienne métrique 200).
Reste la forme propre : DNS par lien dans resolved (le daemon écrit
encore dans `/etc/resolv.conf`) et le bearer dans ModemManager/NM.

**Pistes** :
1. **Option simple (recommandée)** : marquer `rmnet0` `unmanaged` dans NM, laisser
   `systemd-networkd` la gérer avec une métrique de route élevée + DNS
   par interface via `systemd-resolved` → la métrique fait le failover.
2. **Option propre (long)** : remonter l'état PDP/bearer dans ModemManager
   (plugin minimal) pour que NM pilote la 4G comme n'importe quel modem.
3. Vérifier que mmsd/calls ne cassent pas quand l'interface change.

**Critère** : couper le Wi-Fi → le ping continue via 4G en < 10 s ; le rallumer →
retour automatique sur Wi-Fi.

---

## 6. 5G (NSA) 🟠 P1

**Objectif** : accroche NR 5G (NSA ancrée LTE) pour le débit data.

**État actuel** : S5123 5G-capable, mais enregistrement LTE uniquement
(`AT+COPS` format numérique déjà corrigé). Le choix RAT est probablement un
groupe SIPC5 « NET » à réverser.

**Pistes** :
1. Identifier l'IPC « preferred network mode » (auto/5G/LTE/3G) : reverser le
   groupe NET — comparer avec un `logcat -b radio` du stock Android ou les
   sources HAL vendor (`vendor/samsung/.../radio`).
2. Vérifier que le bearer data 5G réutilise bien `rmnet0` (même mécanisme).
3. Une fois l'accroche NR : `mmcli -m any | grep -A5 signal` doit montrer RSRP NR.

**Critère** : indicateur 5G + débit mesurable > 4G sur speedtest.

---

## 7. Caméra 🟡 P2 (long terme)

**Objectif** : au moins une caméra frontale ou arrière fonctionnelle (photo).

**État actuel** : aucun node ISP. L'ISP Samsung FIMC-IS d'Exynos9830 n'a **aucun**
support mainline ; c'est le chantier le plus gros du port.

**Pistes** :
1. Évaluer le portage du driver FIMC-IS depuis le kernel LineageOS c1s (énorme,
   firmware blobs + pipeline media-controller).
2. Alternative improbable : capteur seul via V4L2 sans ISP (qualité dégradée).
3. Prérequis utile : MIPI-CSI + régulateurs capteurs dans le DTS d'abord.

**Difficulté** : maximale — à traiter en tout dernier, après tout le reste.

---

## 8. Capteur de luminosité 🟠 P1

**Objectif** : luminosité automatique sous Phosh.

**État actuel** : aucun capteur déclaré dans le DTS mainline.

**Pistes** :
1. Identifier la référence du capteur : chercher dans le kernel vendor c1s
   (`stk3a5x`, `max440`, `tcs`, `light`) ou `i2cdetect` depuis Linux.
2. Driver mainline iio (ex. `stk3310` et consorts) + node I2C + régulateur.
3. Activer `hardware.sensor.iio.enable` (iio-sensor-proxy) → Phosh autobrightness.

**Critère** : `monitor-sensor` affiche les lux ; Phosh adapte le backlight.

---

## 9. Central inertiel 🟠 P1

**Objectif** : rotation automatique de l'écran (accel/gyro), éventuellement
podomètre / détection de poche.

**État actuel** : aucun node. Chip probable BMI260 ou LSM6DSO (+ éventuellement un
sensor hub Bosch BHI26x chez Samsung) — à confirmer.

**Pistes** :
1. Identifier les références exactes dans le kernel vendor (accel/gyro/sensorhub).
2. Driver mainline correspondant (`bmi260`, `st_lsm6dsx`, ou `bhy2` si hub Bosch)
   + node I2C + interrupt GPIO.
3. `hardware.sensor.iio.enable` → Phosh rotation auto.

**Critère** : `monitor-sensor` affiche l'accel ; pivoter le téléphone → l'écran pivote.

---

## 10. GPS / GNSS 🟡 P2

**Objectif** : position GPS exploitable (geoclue + application cartes, ex. PureMaps).

**État actuel** : rien. Probablement un GNSS Broadcom BCM47755 en I2C (typique des
flagships Samsung 2020) — à confirmer, ou GNSS intégré au S5123.

**Pistes** :
1. Identifier le chip dans le kernel vendor (`bcm47755`, `gnss`, `gps`).
2. Vérifier le support mainline `drivers/gnss/` (bcm47755 pas merged à ma
   connaissance → patchs en amont ou adaptation locale).
3. Si GNSS intégré au modem : reverser l'interface IPC correspondante.
4. Stack userspace : `gnss-share` + geoclue + PureMaps.

**Critère** : fix < 2 min à l'extérieur, position stable dans PureMaps.

---

## 11. Hygiène documentation ○

- `devices/samsung-c1s/README.adoc` est périmé (« TODO: Wi-Fi, audio, modem »
  alors que tout ça marche maintenant) → réactualiser le Hardware Status.
- Envisager de committer `GUIDE-C1S.md` + ce fichier (`TODO-C1S.md`) dans la branche
  pour les sauvegarder sur le fork.

---

## 12. S-Pen (Wacom W9020) 🟠 P1

**Objectif** : le stylet comme entrée — position, pression, bouton,
rejet de paume — utilisable dans GNOME (Xournal++, Sudoku au stylet…).

**État actuel** : aucun node, aucun driver. Le Note20 a un digitizer
**Wacom W9020** sur I2C, firmware `epen/w9020_c1.bin` (dans le dump
vendor) ; le node de référence est dans le DT vendor :
`arch/arm64/boot/dts/samsung/exynos9830-c1_input_common.dtsi` (`&wacom`,
avec `wacom,fw_path` et deux blocs `wacom_elec`).

**Pistes** :
1. Reprendre le driver vendor (`drivers/input/` du kernel universal9830,
   la famille wacom I2C Samsung) et évaluer un port minimal.
2. Comparer avec le `wacom_i2c` mainline (générations EMR plus anciennes) :
   le protocole série des W90xx est-il couvert ?
3. Node I2C dans notre DTS (bus, GPIO irq/rst, régulateur) d'après le DT
   vendor + le firmware dans le paquet `firmware/`.
4. Côté userspace : libinput voit l'outil stylo (pression, bouton gomme).

**Critère** : écrire dans une app de prise de notes avec pression
variable, sans que la paume ne fasse de tracés.

---

## 13. Bluetooth (BCM4375, UART) 🟠 P1

**Objectif** : BT 5.0 — audio (casque/enceinte), périphériques,
partage de connexion.

**État actuel** : rien. Le BCM4375 est la même puce que le Wi-Fi (qui
marche par brcmfmac), mais sa moitié Bluetooth est sur un **UART**
dédiauté ; les firmwares `.hcd` sont déjà dans le dump vendor local :
`bcm4375B1_murata.hcd`, `bcm4375B1_semco.hcd`, `bcm4375B1_semco_sem.hcd`
(deux fournisseits de module selon la révision de la carte).

**Pistes** :
1. Repérer l'UART BT + les GPIO (wake/host-wake) dans le DT vendor et
   les reporter dans notre DTS (serdev).
2. `hci_uart`/`hci_bcm` + `btattach` (baud élevé, flow control) — le
   `.hcd` correspondant au module dans le paquet firmware.
3. Pairing via gnome-bluetooth ; tester l'audio BT avec PipeWire
   (`bluez5` + le codec SBC d'abord, AAC/aptX ensuite si dispo).

**Critère** : une enceinte BT joue PipeWire et un journal d'appels
répond depuis un casque BT.

---

## 14. NFC 🟡 P2

**Objectif** : lire/écrire des tags ; ( très long terme : paiement).

**État actuel** : rien. Samsung 2020 = NXP (PN81xx probable) sur I2C,
driver vendor `nq-nci` ; aucun équivalent mainline direct.

**Pistes** :
1. Identifier le chip exact dans le DT vendor + `proprietary-files`
   (les `nfc_nci.*.so` du dump indiquent la génération).
2. Évaluer un port du driver nq-nci (famille nxp-nci mainline comme
   base si les registres s'en approchent).
3. Firmware/calibration NFC du dump vendor → paquet firmware.

**Critère** : `nfctool`/libnfc lit un tag yelpau.

---

## 15. Empreinte digitale (ultrasonique) 🟡 P2 (bloqué TZ)

**Objectif** : déverrouillage par empreinte.

**État actuel** : rien. Le lecteur ultrasonique sous-écran passe par
**TrustZone/QSEE** (le capteur ne parle qu'au travers des services
 Qualcomm sécurisés) — sans support QTEE mainline (quasi inexistant),
 c'est le composant le plus verrouillé du téléphone avec l'ISP.

**Pistes** : uniquement si un jour un shim QTEE existe ; sinon à
documenter comme définitivement fermé (comme la caméra tant que
l'ISP n'est pas porté).

**Critère** : unlock par empreinte dans Phosh/GNOME (gsm fingerprint
via fprintd).

---

## 16. Vibreur / haptique 🟢 facile P1

**Objectif** : retours haptiques UI (feedbackd) et notifications.

**État actuel** : rien. Le moteur haptique pend au **MAX77705**
(PMIC chargeur) sur un PWM timer — et ça **marche déjà chez VibeOS
sur r8s** (« force feedback, feedbackd, avec une force/pulsion
minimales dans le DT »), même PMIC que le nôtre : le port est direct.

**Pistes** :
1. Le node PWM du DT vendor (`exynos9830-c1*` : quel timer, quelle
   polarité/min) + `pwm-vibrator` mainline dans notre DTS.
2. `feedbackd` est déjà dans la session Phosh → tester la boucle
   complète (tap clavier virtuel, notifications).
3. Régler la force minimale pour que les petits taps restent perceptibles.

**Critère** : un tap sur le clavier virtuel = une impulsion nette.

---

## 17. Outils VibeOS via `vibeos-nix` ○

**Objectif** : valider le packaging local des outils/apps VibeOS
(GNOME 51 patché, session, launcher, apps) sur le c1s — l'équivalent
de l'expérience r8s de pulpoff, en Nix.

**État actuel** : le repo `vibeos-nix` (backup forge.onyx.ovh/
eymeric/vibeos-nix) est **créé mais jamais testé**. La spécialisation
lab `c1s-de-lab.nix` (non committée) l'importe déjà : GNOME 51 + GDM
autologin + overlay `mutter-vibeos` (8 patches : panneau alimenté pour
l'AOD, échelle 3 en 1080) + le module `vibeos` (session, launcher,
apps) par-dessus Phosh désactivé.

**Pistes** :
1. Builder la spécialisation lab (GUIDE §6 : sans flash, via
   `switch-to-configuration`) et la tester au clavier virtuel près.
2. Vérifier que les 8 patches mutter s'appliquent au mutter 51.x de
   CE nixpkgs (déjà annoncé OK) et que la session GDM autologin démarre.
3. Le launcher/session VibeOS + une app (dictate, navi) ; comparer les
   perfs GPU aux retours r8s (leur README donne les repères).
4. Si la session tient : committer `c1s-de-lab.nix` (et revoir
   l'interaction avec Phosh : deux DE sur le même profil).

**Critère** : une session GNOME-51-VibeOS utilisable : écran allumé au
boot, AOD, clavier virtuel, une app au stylet/doigt sans crash GPU.

---

## Méthode de travail

- Modif kernel/DTS → `boot.img` seul (GUIDE §3A) + `fastboot boot` en RAM (§4A).
- Modif NixOS/Phosh → toplevel seul (§3B) + `nix copy` par SSH (§4C), sans reflash.
- Test Plasma/GNOME/Lomiri → spécialisations du lab (§6), `c1s-de-lab.nix`.
- Pousser les builds sur le cache : `nix copy --to ssh-ng://jonquille ...` (§6).
- Chaque réverso IPC : dumper les trames SIPC5 inconnues dans le journal du daemon
  avant de coder leur parsing (`journalctl -u c1s-s5123-modem`).

## 19. MMS 🟡 P2

**Objectif** : envoyer et recevoir des MMS (photos, groupes SMS).

**État actuel** : rien. Le SMS est validé bout en bout et le bearer
data fonctionne (`rmnet0`, PDP cid=1 apn `free`) — les MMS sont un
problème *userspace* : il faut `mmsd` (le daemon MMS de kop316, déjà
packagé dans nixpkgs) configuré avec l'APN et le MMSC de Free
(`mmsfree` + MMSC à confirmer dans la doc opérateur), et soit un
deuxième contexte PDP dédié (cid=2, la daemon a déjà la mécanique
`CGACT`), soit le même bearer si l'APN `free` route le MMSC.

**Pistes** :
1. Confirmer les paramètres Free (APN `mmsfree`, MMSC, proxy éventuel).
2. `services.mmsd` (nixpkgs) + le carrier.conf correspondant ; Phosh
   et Chatty parlent à mmsd nativement.
3. Le daemon : activer un contexte MMS (cid=2) à la demande de mmsd,
   ou vérifier que le MMSC répond sur le bearer `free` existant.
4. Test réel avec un autre téléphone (photo dans les deux sens).

**Critère** : une photo envoyue par MMS arrive chez le correspondant,
et une MMS reçue s'affiche dans Chatty.

---
