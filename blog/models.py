# Code écrit avec l'aide d'un LLM (Claude, Anthropic), relu et adapté.
import math
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Count
from django.urls import reverse
from django.utils import timezone

from .utils import random_name

DEFAULT_ROUND_MINUTES = 2
MIN_ROUND_MINUTES = 1     # précision du prof : une manche dure de 1 à 30 minutes
MAX_ROUND_MINUTES = 30
PRESENCE_SECONDS = 15   # un joueur est « en ligne » s'il a été vu depuis moins de 15 s
ALIAS_LENGTH = 8        # nombre de caractères du pseudo aléatoire


class Post(models.Model):
    """Paramètres d'une partie (on garde le modèle Post du tutoriel de Corey Schafer)."""
    title = models.CharField(max_length=100)
    content = models.TextField()
    date_posted = models.DateTimeField(default=timezone.now)
    author = models.ForeignKey(User, on_delete=models.CASCADE)
    rounds = models.PositiveIntegerField(default=3, validators=[MinValueValidator(1)])
    round_minutes = models.PositiveIntegerField(
        default=DEFAULT_ROUND_MINUTES,
        validators=[MinValueValidator(MIN_ROUND_MINUTES), MaxValueValidator(MAX_ROUND_MINUTES)],
    )
    messages_size = models.PositiveIntegerField(default=200, validators=[MinValueValidator(1)])
    cooldown_messages = models.PositiveIntegerField(default=5)
    min_players = models.PositiveIntegerField(default=2, validators=[MinValueValidator(1)])

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("post-detail", kwargs={"pk": self.pk})

    def round_duration(self):
        return timedelta(minutes=self.round_minutes)


class Game(models.Model):
    """État d'une partie : une seule par Post, créée en même temps que lui."""
    post = models.OneToOneField(Post, on_delete=models.CASCADE, related_name="game")
    started = models.BooleanField(default=False)
    round_number = models.PositiveIntegerField(default=1)
    round_ends_at = models.DateTimeField(null=True, blank=True)
    finished = models.BooleanField(default=False)
    finished_at = models.DateTimeField(null=True, blank=True)
    winner = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="games_won"
    )  # vide si égalité

    def __str__(self):
        return self.post.title

    # ------------------------------------------------------------ lecture

    def current_messages(self):
        """Messages du round en cours."""
        return self.messages.filter(round=self.round_number)

    def players_online(self):
        """Nombre de joueurs vus récemment sur la page de la partie."""
        since = timezone.now() - timedelta(seconds=PRESENCE_SECONDS)
        return self.presences.filter(last_seen__gte=since).count()

    def seconds_left(self):
        if not self.started or self.finished or not self.round_ends_at:
            return 0
        return max(0, int((self.round_ends_at - timezone.now()).total_seconds()))

    def cooldown_left(self, user):
        """Secondes à attendre avant que ce joueur puisse renvoyer un message."""
        last = self.messages.filter(author_message=user).order_by("-time_sent").first()
        if last is None:
            return 0
        elapsed = (timezone.now() - last.time_sent).total_seconds()
        return max(0, math.ceil(self.post.cooldown_messages - elapsed))

    def ranking(self):
        """Classement avec les vrais pseudos : 1 point par round gagné."""
        points = dict(
            self.round_results.filter(winner__isnull=False)
            .order_by()
            .values_list("winner")
            .annotate(total=Count("id"))
        )
        players = User.objects.filter(gameplayer__game=self)
        rows = [{"user": u, "points": points.get(u.id, 0)} for u in players]
        rows.sort(key=lambda row: (-row["points"], row["user"].username.lower()))
        return rows

    # ------------------------------------------------------------ déroulement

    def start_if_ready(self):
        """Lance la partie (et le chrono du round 1) s'il y a assez de joueurs."""
        if self.started or self.players_online() < self.post.min_players:
            return False
        self.started = True
        self.round_ends_at = timezone.now() + self.post.round_duration()
        self.save(update_fields=["started", "round_ends_at"])
        return True

    def resolve_if_due(self):
        """Démarre la partie ou clôture le round si le chrono est à 0."""
        if self.finished:
            return False
        if not self.started:
            self.start_if_ready()
            return False
        if self.round_ends_at is None or timezone.now() < self.round_ends_at:
            return False

        with transaction.atomic():
            game = Game.objects.select_for_update().get(pk=self.pk)
            if game.finished or timezone.now() < game.round_ends_at:
                self.refresh_from_db()   # une autre requête a déjà clôturé le round
                return False
            game.close_round()
        self.refresh_from_db()
        return True

    def close_round(self):
        """Compte les votes, enregistre le gagnant du round puis passe au suivant."""
        rows = list(
            self.ballots.values("target").annotate(total=Count("id")).order_by("-total")[:2]
        )
        winner = None
        if rows and (len(rows) == 1 or rows[0]["total"] > rows[1]["total"]):
            winner = RandomName.objects.select_related("user").get(pk=rows[0]["target"])

        RoundResult.objects.create(
            game=self,
            number=self.round_number,
            winner=winner.user if winner else None,
            winner_alias=winner.name if winner else "",
        )
        self.ballots.all().delete()   # les votes ne servent que pour le round en cours

        if self.round_number >= self.post.rounds:
            self.finish()
        else:
            self.round_number += 1
            self.round_ends_at = timezone.now() + self.post.round_duration()
            self.save()

    def finish(self):
        """Désigne le gagnant (aucun en cas d'égalité) et enregistre les résultats."""
        ranking = self.ranking()
        best = ranking[0]["points"] if ranking else 0
        leaders = [row for row in ranking if row["points"] == best]
        self.winner = leaders[0]["user"] if best > 0 and len(leaders) == 1 else None
        self.finished = True
        self.finished_at = timezone.now()
        self.round_ends_at = None
        self.save()

        GameResult.objects.bulk_create([
            GameResult(game=self, user=row["user"], points=row["points"],
                       won=(row["user"] == self.winner))
            for row in ranking
        ])


class GamePlayer(models.Model):
    """Joueur ayant rejoint la partie ; last_seen est mis à jour à chaque requête."""
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="presences")
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    last_seen = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["game", "user"], name="one_presence_per_player"),
        ]

    @classmethod
    def touch(cls, game, user):
        cls.objects.update_or_create(game=game, user=user, defaults={"last_seen": timezone.now()})


class RandomName(models.Model):
    """Pseudo aléatoire d'un joueur pour un round donné."""
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="players")
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=20)
    round = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["game", "user", "round"], name="unique_alias_per_round"),
            models.UniqueConstraint(fields=["game", "round", "name"], name="unique_name_per_round"),
        ]

    def __str__(self):
        return f"{self.name} (round {self.round})"

    @classmethod
    def for_user(cls, game, user):
        """Pseudo du joueur pour le round en cours (créé à la première demande)."""
        existing = cls.objects.filter(game=game, user=user, round=game.round_number).first()
        if existing:
            return existing
        while True:   # on retire tant que le nom est déjà pris dans ce round
            name = random_name(ALIAS_LENGTH)
            if not cls.objects.filter(game=game, round=game.round_number, name=name).exists():
                return cls.objects.create(game=game, user=user, round=game.round_number, name=name)


class Message(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="messages")
    author_message = models.ForeignKey(User, on_delete=models.CASCADE)
    alias = models.CharField(max_length=20)
    round = models.PositiveIntegerField(default=1)
    message = models.TextField()
    time_sent = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["time_sent"]

    def __str__(self):
        return f"{self.alias}: {self.message[:30]}"

    def clean(self):
        limit = self.game.post.messages_size
        if len(self.message) > limit:
            raise ValidationError(f"Message too long (max {limit} characters).")


class Vote(models.Model):
    """Vote du round en cours : un seul par joueur, modifiable jusqu'à la fin du round."""
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="ballots")
    voter = models.ForeignKey(User, on_delete=models.CASCADE)
    target = models.ForeignKey(RandomName, on_delete=models.CASCADE, related_name="received_votes")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["game", "voter"], name="one_vote_per_player"),
        ]


class RoundResult(models.Model):
    """Résultat d'un round terminé (winner vide = égalité ou aucun vote)."""
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="round_results")
    number = models.PositiveIntegerField()
    winner = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="rounds_won"
    )
    winner_alias = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["game", "number"], name="one_result_per_round"),
        ]


class GameResult(models.Model):
    """Résultat final d'un joueur pour une partie (sert aux graphiques)."""
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="results")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="results")
    points = models.PositiveIntegerField(default=0)
    won = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["game", "user"], name="one_result_per_player"),
        ]
