# Handoff — `samsung-c1s` (Galaxy Note20 5G, Exynos 990)

> Rapport de passation, 5 décembre 2026 (soir).
> Branche : `samsung-c1s-kernel-7.2` — HEAD `b0745b6c`, poussée sur `fork`
> (`git@github.com:hatch01/mobile-nixos.git`).
> Téléphone joignable en `ssh root@172.16.42.1` (RNDIS), session graphique
> Phosh de l'utilisateur `alice` (`/run/user/1000`, `wayland-0`).
> Build/déploiement : voir `GUIDE-C1S.md` (non suivi par git).

Ce document raconte **ce qui a été fait, ce qui est prouvé, ce qui est cassé**
et **par où reprendre**. Lire aussi `devices/samsung-c1s/modem/PROTOCOL.md`
(protocole SIPC5 gelé, avec les traces réelles comme vecteurs de test) et
`TODO-C1S.md` (feuille de route).

---

## 1. État en une minute

| Sujet | État |
|---|---|
| Appel **sortant** (compose → sonnerie → décroché) | ✅ validé sur réseau réel |
| Voix **descendante** (on entend l'autre) | ✅ oreille humaine + peak RDMA8 |
| **DTMF** (menus vocaux) | ✅ validé (menu messagerie réagit au « 3 ») |
| **Haut-parleur** pendant l'appel | ✅ switch ALSA OK (SPK=817 / RCV=0) |
| **Micro / voix montante** | ❌ **KO** — l'autre ne nous entend pas ; WDMA4 reste à 0 |
| Appel **entrant** + décrochage | ⏳ jamais testé sur vrai appel entrant |
| **CLIP** (numéro appelant) | ⏳ heuristique déployée, à confirmer au 1er appel entrant |
| **SMS** émission + réception | ✅ boucle complète validée |
| Radio après appel | ⚠️ retombe en « searching » ; le watchdog n'a **pas** redémarré le modem cette fois |
| Waydroid + WhatsApp | ✅ installé/lancé, configuration utilisateur en cours |

**Le prochain gros morceau est donc le micro montant.** Tout le reste du chemin
d'appel (signalisation, audio descendant, haut-parleur, raccrochage) est prouvé.

---

## 2. Ce qui a été implémenté aujourd'hui

### 2.1 Couche audio d'appel (firmware ABOX « calliope »)

Le son d'un appel ne passe **pas** par PipeWire : il tourne dans le firmware
calliope de l'ABOX, qui prend la voix du modem dans la zone PCIe
(`0xF4200000`), la mixe dans **RDMA8** (écouteur/HP) et renvoie les micros via
**WDMA4** au modem. L'AP ne fait que :

1. ouvrir un flux playback `hw:1,0` (S32_LE) et un flux capture `hw:1,1`
   (S16_LE) pour garder alimentés les amplis, UAIF2, UAIF6 et les micros ;
2. démarrer le firmware (`echo boot > /sys/kernel/debug/exynos990-abox/firmware`) ;
3. lui donner la sonnette du modem (`doorbell BAR0+0x70000`) ;
4. router l'appel (`echo "call handset|speaker" > .../firmware`) ;
5. tout couper au raccrochage (`hangup`, `stop`) + `SND 09:09 off`.

Fichier : `devices/samsung-c1s/modem/exynos-callaudio` (adapté de VibeOS
`image/s20/exynos-callaudio`, licence MIT). Appelé par `s5123_cpd.py` juste
après `SND 09:09 on` et au dernier raccrochage.

### 2.2 Correctifs protocole SIPC5 (groupe CALL 0x02)

Ils ont débloqué les appels réels :

- **compose sortant** : payload aligné sur `ipc_call_outgoing_data` (octet
  `unknown` initial, `identity=0`, préfixe `0x00`/`0x11`, numéro sans `+`) ;
- **ANSWER et RELEASE étaient inversés** : décrocher = `0x02/0x04`,
  raccrocher = `0x02/0x03` (bug historique corrigé) ;
- **CALL_STATUS** : l'état est à `p[3]` (`1` DIALING, `5` CONNECTING,
  `3` CONNECTED, `4` RELEASED) ;
- **DTMF** : `AT+VTS` → `IPC_CALL_BURST_DTMF` (`0x02/0x07`) ;
- **SND** : `09:09 EXEC 01/00` pour activer/couper le PCM voix du modem ;
- **PLMN** : `AT+COPS=0/1` fait un vrai `NET_PLMN_SEL` (`0x08/0x02`) ;
- **CLIP** : heuristique défensive dans `s5123_cpd.py` (`maybe_clip`) qui
  cherche une suite de 8–15 chiffres ASCII dans `CALL_INCOMING` (`0x02/0x02`)
  ou `CALL_LINE_ID` (`0x02/0x0A`) et émet `+CLIP`. **Le format exact reste
  inconnu** : le premier vrai appel entrant doit être capturé dans le journal
  pour le figer dans `PROTOCOL.md`.

### 2.3 Auto-PIN + watchdog radio

- PIN1 lu dans `/var/lib/s5123/sim-pin` et envoyé automatiquement.
- Watchdog dans `s5123_cpd.py` : si `reg_stat ∈ {1,5}` **ou** trafic
  RSSI/NET récent (< 150 s) → considéré vivant. Sinon : relance
  `NET_PLMN_SEL` auto, puis après 120 s force un cold boot du modem via
  `/run/s5123-force-boot` (consommé par `s5123_boot.py`).

### 2.4 `org.mobian_project.CallAudio` (boutons haut-parleur / micro)

Le `callaudiod` de GNOME Calls **SIGSEGV** sur cette carte et, pire, répondait
au nom D-Bus puis le verrouillait sans permettre le remplacement. Remplacé par
un service utilisateur maison : `devices/samsung-c1s/audio/exynos-callaudiod`.

Ce qu'il fait sur la carte (pas sur PipeWire) :

- `SelectMode(1)` : `Mic Select = Main + Sub`, route écouteur par défaut ;
- `EnableSpeaker(true)` : `SPK Digital PCM Volume=817`, `RCV=0`,
  `Call Speaker Switch=on` (et l'inverse) ;
- `MuteMic(true)` : `Call Mic Switch=off` (volume DMA micro à 0 côté firmware).

Points importants déjà réglés :

- l'unité utilisateur force `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus`
  (`mkForce` sur PATH aussi) ;
- `ExecStartPre = pkill -f bin/callaudiod` évince le callaudiod activé par
  D-Bus avant de prendre le nom (le stub overlay forçait un rebuild complet de
  `calls` depuis les sources — abandonné pour l'instant) ;
- `ucm_levels()` garde la **première** valeur de chaque contrôle dans
  `HiFi.conf` (la section Earpiece répète `SPK=0`, ce qui rendait le HP muet).

Vérifier que le nom est bien possédé par notre daemon :

```sh
ssh root@172.16.42.1 'runuser -u alice -- /run/current-system/sw/bin/bash /tmp/who2.sh'
# owner cmd doit contenir .../exynos-callaudiod, pid = MainPID du service
```

(`/tmp/who2.sh` est un petit script de diagnostic laissé sur le téléphone ;
il interroge `busctl --user GetNameOwner` + `GetConnectionUnixProcessID`.)

### 2.5 Divers

- **Waydroid** activé (image VANILLA), initialisé, session lancée ;
  WhatsApp officiel installé depuis `/var/tmp/whatsapp.apk`.
- `alsa-utils` ajouté ; `alice` dans les groupes `render` et `input`.
- `PROTOCOL.md` créé (protocole validé + traces golden).
- `TODO-C1S.md` mis à jour ; dépôt nettoyé (un seul worktree
  `c1s/mobile-nixos`, plus `c1s-lk3rd` et `robotnix_config` à côté).

---

## 3. Fichiers clés

| Fichier | Rôle |
|---|---|
| `devices/samsung-c1s/modem/s5123_cpd.py` | daemon SIPC5/AT/RFS, états d'appel, DTMF, SND, auto-PIN, watchdog |
| `devices/samsung-c1s/modem/s5123_boot.py` | boot SPI du modem, cold boot forcé |
| `devices/samsung-c1s/modem/exynos-callaudio` | démarrage firmware calliope + routes + keep-alive |
| `devices/samsung-c1s/audio/exynos-callaudiod` | service D-Bus session `org.mobian_project.CallAudio` |
| `devices/samsung-c1s/default.nix` | unités systemd modem/CallAudio, UCM, firmwares, env |
| `devices/samsung-c1s/firmware/default.nix` | blobs BCM Wi-Fi + ABOX (calliope/rxse/txse) |
| `devices/samsung-c1s/ucm2/HiFi.conf` | mixers par défaut (SPK/RCV/Mic Select) |
| `devices/samsung-c1s/modem/PROTOCOL.md` | **contrat de protocole** + traces réelles |
| `c1s-phosh.nix` | config Phosh, Waydroid, paquets, groupes |
| `GUIDE-C1S.md` / `TODO-C1S.md` | guide build/flash et roadmap (hors git pour GUIDE) |

Kernel : `pulpoff/linux-r8s` `1058a762` (7.2.15) + patches c1s
(`devices/samsung-c1s/kernel/`). Le driver ABOX est
`sound/soc/samsung/exynos990-abox.c` ; les micros PDM sont
`sound/soc/samsung/exynos990-vts-slif.c`.

---

## 4. Preuves du dernier appel réel (à conserver)

Appel sortant vers `0783479279` le 05/12 :

```
18:47:51 Voice dial: 0783479279
18:47:51 IPC CALL 0x02/0x05 ... 000100010000   (DIALING)
18:47:51 Call audio: SND 09:09 -> modem voice PCM on
18:47:53 [callaudiod] EnableSpeaker(True) → SPK=817 RCV=0, Call Speaker Switch=on
18:47:56 IPC CALL 0x02/0x05 ... 000100050000   (CONNECTING)
18:47:59 IPC CALL 0x02/0x05 ... 000100030000   (CONNECTED)
18:48:10/11 [callaudiod] MuteMic(True) puis MuteMic(False)  (test utilisateur)
18:48:18 Call audio: SND 09:09 -> modem voice PCM off
18:48:18 IPC CALL 0x02/0x05 ... 000100040005   (RELEASED / NORMAL)
```

Surveillance du peak-mètre (`/sys/kernel/debug/exynos990-abox/firmware`,
échantillon toutes les 2 s) :

```
18:48:02 peaks: RDMA8 1  WDMA4 0
18:48:06 peaks: RDMA8 21 WDMA4 0
... 156 échantillons, WDMA4 = 0 partout
```

→ **descente OK** (on a entendu l'ami, RDMA8 bouge), **montée muette**
(WDMA4 à 0), et l'ami ne nous a pas entendus. `Call Mic Switch` était bien
`on`, `Mic Select = Main + Sub`, et le firmware se déclarait `mic on`.

SMS : boucle envoyée → reçue en ~1 s, PDU complète dans le journal
(`IPC SMS 0x04/0x02 ...`) — émission/réception intactes après les changements
appels.

---

## 5. BUG PRIORITAIRE — micro montant (uplink) KO

### 5.1 Ce qui est déjà écarté

- **Matériel micro** : l'enregistrement média fonctionne (les deux PDM via
  VTS SLIF) ; le device capture existe :
  `card 1: S20FE, device 1: Mic vts-slif-1`.
- **Chemin ALSA** : `arecord -D hw:1,1` est le bon device ; le keep-alive
  était lancé (aucun log « keep-alive streams not running »).
- **Boutons** : `Call Mic Switch=on`, `Mic Select=Main + Sub`, mute testé
  dans les deux sens.
- **Firmware** : `mic on` dans la ligne d'état ; pas de faute SysMMU dans
  `dmesg`.

### 5.2 Hypothèses (par ordre de probabilité)

1. **Le chemin VTS → UAIF6 → NSRC4 → WDMA4 n'est pas (re)programmé après le
   boot du firmware.** `abox_fw_route(ROUTE_CALL)` ouvre/trigge WDMA4 côté
   firmware, mais la config NSRC4/route UAIF6 est faite par `abox_hw_init()`
   au probe/resume de l'AP. Si `echo boot` a réinitialisé l'ABOX, le micro
   n'arrive plus dans WDMA4. Le keep-alive `arecord` n'y change rien.
   **C'est l'hypothèse la plus probable au vu de `WDMA4 == 0` constant.**
2. **Conflit de propriété du DMA WDMA4** entre le PCM capture de l'AP
   (arecord) et le firmware, qui reprogramme le même canal.
3. **`call_effects=0`** (défaut du module). Le chemin de base
   `WDMA4 → VSS_TXADAPTER → VSSIF_TX` existe sans effets, mais le vrai profil
   stock utilise TXSE1/TXSE2 (`call_effects=1`) ; à tester, sans garantie que
   ça explique un WDMA4 à zéro.
4. **Mauvais mapping `Mic Select`** pour l'appel (`Main + Sub` = `0x20`) ;
   tester `Main` seul.
5. **Uplink modem** : le PCM voix du modem est activé (`SND 09:09 01`), mais
   peut-être qu'un autre réglage/ordre est nécessaire.

### 5.3 Test décisif intégré au kernel : la boucle micro

Le driver expose une route **loopback** qui renvoie WDMA4 directement dans
RDMA8, **sans modem** :

```sh
FW=/sys/kernel/debug/exynos990-abox/firmware
echo boot > $FW
# garder le PCM micro/HP alimenté (ou utiliser exynos-callaudio start, puis
# remplacer la route) :
aplay -D hw:1,0 -f S32_LE -r 48000 -c 2 -t raw -q /dev/zero >/dev/null 2>&1 &
arecord -D hw:1,1 -f S16_LE -r 48000 -c 2 -t raw -q /dev/null >/dev/null 2>&1 &
sleep 1
echo loop > $FW          # micros → RDMA8 (on doit s'entendre dans l'HP/écouteur)
watch -n1 'grep -o "peaks:.*" /sys/kernel/debug/exynos990-abox/firmware'
```

- **WDMA4 bouge + on s'entend** → le chemin micro est bon ; le bug est dans
  la route d'appel (VSS/TX ou modem).
- **WDMA4 reste 0** → le micro ne rentre pas dans l'ABOX ; chercher côté
  VTS/NSRC4/UAIF6, conflit WDMA4, ou ordre boot/keep-alive.

Ne pas oublier de nettoyer :

```sh
echo hangup > $FW; echo stop > $FW
pkill -f 'aplay -D hw:1,0'; pkill -f 'arecord -D hw:1,1'
```

### 5.4 Diagnostic à faire **pendant** un vrai appel

À capturer en même temps (c'est ce qui manquait au dernier test) :

```sh
FW=/sys/kernel/debug/exynos990-abox/firmware
date; cat $FW                                  # "route 3", DMAs running, peaks
cat /proc/asound/card1/pcm1c/sub0/status        # must be RUNNING
ps -ef | grep -E 'arecord|aplay' | grep -v grep # keep-alive vivant ?
amixer -c1 cget name='Call Mic Switch'
amixer -c1 cget name='Mic Select'
dmesg | tail -30
```

Interpréter :

- `DMAs running 0x…` : vérifier que le bit WDMA4 est allumé ;
- `peaks: RDMA8 … WDMA4 …` : si WDMA4 bouge ici mais que l'autre n'entend
  rien → problème VSS/modulation côté modem ;
- si `pcm1c` n'est pas `RUNNING` → le keep-alive n'a pas réellement démarré
  (PipeWire tient peut-être la carte) : c'est la cause n°1.

### 5.5 Comparaison utile

VibeOS (S20 FE, même Exynos 990) fait tourner ce chemin avec succès. Récupérer
leur version de référence :

```sh
git clone --depth 1 --filter=blob:none --sparse https://github.com/pulpoff/vibeos
cd vibeos && git sparse-checkout set image
# image/s20/exynos-callaudio, image/s20/exynos-callaudiod
```

Différences notables avec notre port :

- ils gardent les flux via **PipeWire** (`pw-cat` en tant qu'utilisateur de
  session), pas via `aplay/arecord` bruts ;
- ils basculent la carte sur un profil PipeWire **« Voice Call »** (UCM avec
  `hw:0,2 Call Record`) pour l'enregistrement d'appel — nous n'avons pas ce
  verbe UCM ni ce PCM sur c1s ;
- leur kernel cible `r8s`, le nôtre `c1s` : DTS/régulateurs/pinctrl des micros
  peuvent différer.

---

## 6. Appel entrant + CLIP (à valider)

Jamais testé depuis la correction ANSWER/RELEASE : l'ancien code envoyait
`RELEASE` en croyant répondre. Pour valider, il faut qu'un proche appelle :

1. noter la trace brute du journal :
   `journalctl -u c1s-s5123-modem -f | grep -E 'IPC CALL|CLIP'` ;
2. vérifier que `RING` arrive, que l'UI Calls sonne, que **décrocher**
   envoie bien `0x02/0x04` et que la voix passe ;
3. vérifier le `+CLIP` (numéro affiché) et **figer le format réel de
   `CALL_LINE_ID` / `CALL_INCOMING` dans `PROTOCOL.md`** (l'heuristique
   actuelle est volontairement tolérante).

---

## 7. Régression radio post-appel (réouverte)

Après le raccrochage de 18:48, le modem est retombé dans l'état dégradé :

```
18:48:19 NET_REGIST 0502…  reg_stat=1 (HOME)
18:48:19 NET_REGIST 0501…  reg_stat=2 (searching)
18:48:19 NET_REGIST 0507…  reg_stat=0 (l'état 0x07 déjà vu)
18:51→18:56 : ModemManager renvoie AT+COPS=0 toutes les ~63 s
              état mmcli : searching, 0 %, detached
```

**Le watchdog n'a pas déclenché de cold boot** (aucun log `Watchdog:` entre
18:48 et 18:56). Cause probable : `last_radio_rx` est rafraîchi par du trafic
**RSSI/NET (0x07/0x08)** alors que le modem n'est **pas enregistré** ; la
condition `reg_stat ∈ {1,5} OR rx récent < 150 s` ne voit donc jamais un
« silence » et n'escalade pas.

Pistes de correction :

- ne compter comme vivacité **que** `NET_REGIST` en HOME/ROAMING, pas le
  simple RSSI ;
- ou déclencher dès que `reg_stat == 0` pendant N secondes, même avec du
  trafic ;
- ou escalader après N tentatives `COPS` infructueuses (compteur), au lieu
  d'un timer absolu.

Récupération manuelle immédiate (si besoin) :

```sh
ssh root@172.16.42.1 'touch /run/s5123-force-boot && systemctl restart c1s-s5123-modem'
# attendre ~10 s, puis : mmcli -m any | grep -iE "state|registration"
```

À confirmer en conditions réelles : après un appel entrant **et** sortant,
laisser le watchdog agir et vérifier qu'il revient bien en HOME.

---

## 8. Déploiement / build (rappel)

```sh
cd /home/eymeric/code_bidouille/projet/c1s/mobile-nixos

# build du toplevel Phosh
nom-build --argstr device samsung-c1s --argstr system aarch64-linux \
  --arg configuration ./c1s-phosh.nix -A config.system.build.toplevel \
  -o result-c1s-toplevel

SYS=$(readlink -f result-c1s-toplevel)
nix copy --to ssh://root@172.16.42.1 "$SYS"
ssh root@172.16.42.1 "nix-env -p /nix/var/nix/profiles/system --set $SYS && \
  /nix/var/nix/profiles/system/bin/switch-to-configuration switch"

# le switch tue souvent Phosh : le relancer
ssh root@172.16.42.1 'systemctl restart phosh'

# recharger le service utilisateur après un changement de son code
ssh root@172.16.42.1 'runuser -u alice -- bash -c "
  export XDG_RUNTIME_DIR=/run/user/1000
  systemctl --user daemon-reload
  systemctl --user restart exynos-callaudiod"'
```

Système actuellement déployé :
`/nix/store/4s26jg8snd4k2v2ib4isjm9v3chf79rf-nixos-system-nixos-26.11pre1031299.0bb7ec54c848`
(commit `b0745b6c`, CLIP inclus). La branche est poussée sur `fork`.

---

## 9. Détails utiles / pièges

- **Cartes ALSA** : carte `0` = Loopback, carte `1` = `S20FE` (ABOX). Ne pas
  se tromper : le code utilise `CARD=1` (`hw:1,0` playback, `hw:1,1` capture).
- **Firmware debugfs** : `/sys/kernel/debug/exynos990-abox/firmware`
  (`boot`, `stop`, `call handset|speaker`, `hangup`, `tone`, `loop`,
  `doorbell`, `peek`, `get`, `sys`, `cfg`, `ctl`).
- **Modem PCI** : `0001:01:00.0`, BAR0 + `0x70000` = sonnette VSS.
- **Paramètres module** utiles :
  `/sys/module/snd_soc_exynos990_abox/parameters/call_effects` (0 par défaut ;
  1 = annulation d'écho/bruit montante, 2 = aussi descendante),
  `fw_rdma_bits=24`, `fw_rdma_period=240`.
- **`mmcli`** peut dire `Call failed: … not in unknown state, cannot start it`
  alors que l'ATD part quand même ; vérifier `mmcli -m any` (enregistrement)
  avant de conclure à un bug d'appel.
- **Waydroid** : session déjà initialisée ; WhatsApp installé mais la
  configuration du compte est côté utilisateur.
- **Hacks à nettoyer** (dette assumée) : `pkill callaudiod` dans
  `ExecStartPre`, `DBUS_SESSION_BUS_ADDRESS` codé en dur sur `/run/user/1000`,
  heuristique CLIP, et le gros daemon Python (voir §10).

---

## 10. Après le micro : le rewrite propre

Le Python a fait son travail de découverte ; le protocole est maintenant
**gelé** dans `PROTOCOL.md` avec des traces réelles. Plan validé avec
l'utilisateur : réécrire dans un **repo séparé `s5123-cpd` en Rust**
(crates `protocol` avec tests golden, `at`, `rfs`, machine à états, un seul
binaire `s5123 boot|cpd|callaudio`). Le Python reste la référence jusqu'à
parité. **Ne pas commencer le rewrite avant d'avoir réglé le micro montant**
et confirmé l'appel entrant : chaque découverte doit d'abord enrichir
`PROTOCOL.md`.

---

## 11. Ordre de reprise conseillé

1. **Micro montant** : test boucle `echo loop` (§5.3), puis diagnostic en
   appel réel (§5.4). C'est le seul bloquant fonctionnel des appels.
2. **Appel entrant + CLIP** : demander à un proche d'appeler, capturer les
   trames, corriger et figer le format.
3. **Watchdog radio** : corriger la condition de vivacité (§7), valider un
   retour en HOME automatique après appel.
4. Ensuite seulement : hygiène (callaudiod stub propre, chemins D-Bus),
   puis rewrite Rust et les autres items de `TODO-C1S.md`.

---

## 12. Séance du 5 décembre (soir) — LE MICRO EST CORRIGÉ ✅

Le §5 (micro montant) est résolu. Résumé exécutable ; le détail gelé
est dans `modem/PROTOCOL.md` (annexe ABOX).

### 12.1 Ce que le « WDMA4 = 0 » du dernier appel voulait vraiment dire

Rien. Le firmware programme WDMA4 vers un staging **SRAM**
(`0x18d66000`) et copie chaque période vers ses entités fw-DRAM
(`peek 0x11941C8`…), en ignorant le buffer que lui donne le kernel :
le peak-mètre `WDMA4` de `$FW` mesure un buffer mort. La sonde fiable
de l'uplink est le `peek` des entités (parole = ±milliers, silence =
±quelques unités). Vérifié aussi : tous les registres (ROUTE_CTRL1,
SPUM, UAIF6, CMU) restent corrects sous firmware — la route
VTS→UAIF6→NSRC4→WDMA4 n'a jamais été en cause.

### 12.2 La vraie panne : les blobs calliope du mauvais modèle

L'ancien `firmware/abx/` venait d'un arbre vendor **x1s** (Note20
Ultra), fw `54554b30` : ses entités se remplissaient de vraie parole,
mais son txadapter envoyait le 48 kHz des micros dans la zone voix
**32 kHz** du modem sans conversion (fwlog : 2545 lignes
`32000 -> 48000` en descendant, **zéro** `48000 -> 32000` en
montant) → l'interlocuteur entendait crépiter puis rien. Les blobs du
vendor **LineageOS c1s officiel** (build lineage-24.0-20261122, fw
`54574230`) font marcher l'uplink : validé sur un appel 666
(messagerie Free) par enregistrement + réécoute de l'annonce.

### 12.3 Déroulé de la séance (utile pour refaire les gestes)

1. `echo loop` : négatif (mais le test était biaisé — RDMA8 reste
   stoppé en route loop sans watchdog, mux « Signaled but not
   updated » ; ne jugez jamais l'uplink à l'oreille en route loop).
2. debugfs découverts : `regs` (dump SFR complet), `fwlog` (le journal
   du calliope), `pci` (pages actives de la zone voix).
3. `peek` des entités : parole réelle présente sous firmware → la
   panne était en aval.
4. Appels 666 auto (`mmcli`) avec monitoring : le fw consomme les
   entités pendant l'appel connecté ; `txadapter_source_update…`
   actif ; l'enregistrement serveur crépitait (blobs x1s).
5. Swap de blobs **sans rebuild** :
   `echo /tmp/fwtest > /sys/module/firmware_class/parameters/path`
   puis stop/boot → version `54574230` → **LE MICRO MARCHE**
   (annonces enregistrées + relues propres).
6. Blocage d'itération identifié : chaque appel dégrade la radio
   (searching ~1 min après) ; composer sur radio dégradée → rejet
   immédiat cause `0x18` ; cold boot manuel (`/run/s5123-force-boot`)
   pour retrouver HOME.

### 12.4 Commité dans la foulée

- `firmware/abx/` : blobs LineageOS c1s officiels (uplink fixe) ;
  provenance et hashes documentés dans `firmware/default.nix`.
- `s5123_cpd.py` : le watchdog ne compte que HOME/ROAMING comme
  vivacité (le bavard RSSI/NET non-inscrit masquait l'état dégradé) ;
  150 s non-inscrit → COPS, +120 s → cold boot.
- `PROTOCOL.md` : annexe ABOX (staging SRAM, entités, états, 32 kHz,
  méthode de test des blobs, 0x18 sur radio dégradée).
- `TODO-C1S.md` : appel sortant validé bout en bout ; restent entrant,
  CLIP, appel long.

### 12.5 Reprise conseillée

1. **Appel entrant + CLIP** (dernier grand inconnu des appels) : le
   monitoring des entités + fwlog est prêt ; faire appeler le téléphone.
2. **Valider le watchdog** en conditions réelles : après un appel,
   laisser faire — HOME doit revenir seul en ≤ ~4,5 min.
3. Petit bug repéré : un compose rejeté (cause 0x18) laisse la route
   ABOX active (le chemin RELEASED≠cause 5 ne passe pas par
   `callaudio_stop`) — à corriger dans `s5123_cpd.py`.
4. Qualité sur appel long (1-2 min de conversation) avec les bons
   blobs — et `call_effects=1` (TXSE) retenter maintenant que les
   blobs sains sont en place.
