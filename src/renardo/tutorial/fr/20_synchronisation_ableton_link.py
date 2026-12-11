# Tutoriel 20 : Synchronisation Ableton Link

# Ableton Link est un protocole qui partage le tempo et la phase entre des
# applications musicales (Ableton Live, d'autres instances de Renardo, des
# applications iOS...) sur le même ordinateur ou le même réseau local.

# === 1. ACTIVER / DÉSACTIVER LINK ===

# Active la synchronisation Ableton Link
Clock.sync_to_link()

# Affiche l'état de Link : tempo, temps, phase / quantum, nombre de pairs,
# métrique, lookahead, output offsets et pilote de tempo TimeVar
Clock.link_status()
# Avec Live connecté, vous devriez voir "Peers: 1" (ou plus)

# Désactive Ableton Link (l'horloge continue de tourner, sans saut)
Clock.sync_to_link(enabled=False)

# Si aucun pair n'est détecté :
# - vérifiez que Link est activé dans l'autre application
# - vérifiez le pare-feu (Link utilise le port UDP 20808)
# - vérifiez que tous les appareils sont sur le même réseau local

# === 2. FONCTIONNEMENT DE LA SYNCHRONISATION ===

# - Quand Link est actif, le temps (beat) de Renardo EST le beat Link (sans
#   décalage), et une mesure de Renardo commence là où commence une mesure
#   de Live.
# - Un évènement prévu au beat N doit être entendu quand Live joue le beat N
#   (le métronome de Live clique sur les beats Link).
# - Renardo calcule les évènements d'un beat un peu en avance : c'est
#   Clock.lookahead (en secondes, 0.25 par défaut). Ce n'est qu'une marge de
#   sécurité contre les retards de calcul : il ne déplace PAS les notes.
# - Augmentez-le si votre machine est lente et que des notes arrivent en
#   retard (Clock.latency est un alias de Clock.lookahead) :
Clock.lookahead = 0.5

Clock.lookahead = 0.25

# === 3. PRÉREQUIS POUR L'ALIGNEMENT DES MESURES ===

# Link partage le tempo et le beat, mais ni la métrique ni la mesure.
# Pour que les mesures de Renardo commencent sur celles de Live :
# - réglez à la main dans Live la même métrique que dans Renardo
#   (Clock.meter, 4/4 par défaut) : Link ne la transmet pas ;
# - mettez la Global Quantization de Live (le menu à côté du métronome dans
#   la barre de contrôle de Live) à 1 Bar (ou plus).
# Renardo utilise une mesure (Clock.bar_length()) comme quantum Link : le
# premier temps d'une mesure de Renardo tombe sur le premier temps de Live.

# === 4. CALIBRATION : ALIGNER LES NOTES MIDI DE RENARDO SUR LE MÉTRONOME DE LIVE ===

# Live met quelques millisecondes entre le moment où il reçoit une note MIDI
# et le moment où elle est entendue. Clock.midi_offset (en secondes,
# indépendant du tempo) envoie toutes les notes MIDI plus tôt (valeurs
# négatives) ou plus tard (valeurs positives) pour le compenser. Trouvez la
# valeur à l'oreille, une fois pour toutes :

# a. Dans Live : activez Link et le métronome, réglez 4/4 et la Global
#    Quantization à 1 Bar, et créez une piste MIDI avec un instrument qui
#    reçoit la sortie MIDI de Renardo sur le canal 1 (monitor "In" ou piste
#    armée). Le MIDI de Renardo passe par SuperCollider (Renardo.midi(),
#    démarré avec le backend SuperCollider) vers un port MIDI, le bus IAC
#    sur macOS.

# b. Dans Renardo : activez Link et jouez une note aiguë sur chaque premier
#    temps et rien d'autre (une note par mesure)
Clock.sync_to_link()
m1 >> MidiOut(0, oct=7, dur=4, channel=0)

# (Avec le backend Ableton, utilisez plutôt l'instrument de la piste, par
#  exemple : m1 >> mylead(0, oct=7, dur=4))

# c. Écoutez la note et le clic aigu de Live (premier temps). Si la note
#    arrive après le clic, avancez les notes MIDI par pas de 0.01 seconde.
#    Les valeurs typiques sont entre -0.01 et -0.10.
Clock.midi_offset = -0.01

Clock.midi_offset = -0.02

Clock.midi_offset = -0.03

# Ou exécutez cette ligne plusieurs fois (et += 0.01 si vous êtes allé trop loin)
Clock.midi_offset -= 0.01

# d. Arrêtez-vous quand la note se confond avec le clic aigu. Affichez la valeur :
print(round(Clock.midi_offset, 3))

# e. Clock.midi_offset ne dure que le temps de la session. Pour conserver la
#    valeur, enregistrez-la dans les settings (clé MIDI_OUTPUT_OFFSET du
#    groupe core, dans le fichier settings.toml de votre dossier utilisateur
#    Renardo) :
settings.set("core.MIDI_OUTPUT_OFFSET", round(Clock.midi_offset, 3))
settings.save_to_file()

m1.stop()

# La même valeur reste valable à tous les tempos. Clock.midi_nudge est un
# alias de Clock.midi_offset : les anciens tutoriels et sets qui l'utilisent
# continuent de fonctionner.

# === 5. OFFSET AUDIO (SUPERCOLLIDER) ===

# Clock.audio_offset (en secondes, setting AUDIO_OUTPUT_OFFSET) fait de même
# pour les sons de SuperCollider ; sa calibration avec Live n'est pas encore
# couverte.
Clock.audio_offset = 0.0

# === 6. CHANGER LA MÉTRIQUE AVEC LINK ===

# Avec Link, un changement de métrique est appliqué au début de la mesure
# suivante : les mesures de Renardo se réalignent alors sur la nouvelle
# grille, avec un saut de beat ponctuel possible. Changez aussi la métrique
# dans Live à la main.
Clock.meter = (3, 4)

Clock.meter = (4, 4)

# === 7. TEMPO AVEC LINK ===

# Un nombre change le tempo de toutes les applications Link à la mesure suivante
Clock.bpm = 140

# Une var change le tempo par paliers : Live suit chaque palier exactement sur son beat
Clock.bpm = var([120, 140], 8)

# Une linvar change le tempo en continu : Link reçoit un nouveau tempo tous
# les Clock.link_tempo_period beats (1 par défaut)
Clock.bpm = linvar([100, 140], 16)

Clock.link_tempo_period = 2

# Tant qu'un tempo TimeVar est actif, il l'emporte sur les changements de
# tempo faits dans Live. Un nombre arrête la TimeVar et revient à un tempo fixe
Clock.bpm = 120

# === EXEMPLE ===

Clock.sync_to_link()

d1 >> play("x-o-", dur=1)
b1 >> bass([0, 0, 3, 5], dur=0.5)
p1 >> pluck(P[0, 2, 4, 7].amen(), dur=1/4)

Clock.clear()

Clock.sync_to_link(enabled=False)
