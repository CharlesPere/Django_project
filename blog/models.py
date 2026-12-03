from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Count, F
from django.urls import reverse
from django.utils import timezone

from .utils import random_name

ROUND_SECONDS = 120
DEL_POST_SECONDS = 10   # suppression du post 10 s après la fin de la partie
PRESENCE_SECONDS = 15   # un joueur est « en ligne » s'il a été vu depuis moins de 15 s


class Post(models.Model):
    title = models.CharField(max_length=100)
    content = models.TextField()
    date_posted = models.DateTimeField(default=timezone.now)
    author = models.ForeignKey(User, on_delete=models.CASCADE)
    rounds = models.PositiveIntegerField(default=3)
    round_time = models.PositiveIntegerField(default=ROUND_SECONDS)
    messages_size = models.PositiveIntegerField(default=200)
    cooldown_messages = models.PositiveIntegerField(default=5)
    min_players = models.PositiveIntegerField(default=2)
    allow_agents = models.BooleanField(default=False)

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("post-detail", kwargs={"pk": self.pk})


class Game(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="games")
    started = models.BooleanField(default=False)
    round_number = models.PositiveIntegerField(default=1)
    round_ends_at = models.DateTimeField(null=True, blank=True)
    finished = models.BooleanField(default=False)
    finished_at = models.DateTimeField(null=True, blank=True)
    last_winner = models.CharField(max_length=20, blank=True)

    def votes(self):
        """Renvoie {alias: nombre de votes} pour le round en cours."""
        rows = self.ballots.values("target__name").annotate(total=Count("id"))
        return {row["target__name"]: row["total"] for row in rows}

    def players_online(self):
        """Nombre de joueurs vus récemment sur la page de la partie."""
        since = timezone.now() - timedelta(seconds=PRESENCE_SECONDS)
        return self.presences.filter(last_seen__gte=since).count()

    def start_if_ready(self):
        """Lance la partie (et le chrono du round 1) si players_on >= min_players."""
        if self.started or self.players_online() < self.post.min_players:
            return False
        with transaction.atomic():
            game = Game.objects.select_for_update().get(pk=self.pk)
            if game.started:  # un autre processus l'a déjà lancée
                self.refresh_from_db()
                return False
            game.started = True
            game.round_ends_at = timezone.now() + timedelta(seconds=self.post.round_time)
            game.save(update_fields=["started", "round_ends_at"])
        self.refresh_from_db()
        return True

    def seconds_left(self):
        if not self.started or self.finished or not self.round_ends_at:
            return 0
        return max(0, int((self.round_ends_at - timezone.now()).total_seconds()))

    def seconds_before_delete(self):
        """Secondes avant la suppression du post (None si la partie n'est pas finie)."""
        if not self.finished or not self.finished_at:
            return None
        end = self.finished_at + timedelta(seconds=DEL_POST_SECONDS)
        return max(0, int((end - timezone.now()).total_seconds()))

    def delete_if_expired(self):
        """Supprime le post (et donc le jeu) une fois le délai écoulé."""
        if self.seconds_before_delete() == 0:
            self.post.delete()   # cascade : Game, Message, RandomName, Vote, Score
            return True
        return False

    def archive_results(self):
        """Enregistre le résultat de chaque joueur avant la suppression de la partie."""
        users = list(User.objects.filter(randomname__game=self).distinct())
        points = {s.user_id: s.points for s in self.scores.all()}
        best = max(points.values(), default=0)

        results = []
        for u in users:
            p = points.get(u.id, 0)
            results.append(GameResult(
                user=u,
                post_title=self.post.title,
                points=p,
                rank=1 + sum(1 for x in users if points.get(x.id, 0) > p),
                won=(p == best and best > 0),
                players=len(users),
                rounds=self.post.rounds,
            ))
        GameResult.objects.bulk_create(results)

    def resolve_if_due(self):
        """Termine le round si le chrono est à 0. Renvoie True si un round a été clôturé."""
        if self.finished:
            return False

        if not self.started:  # salle d'attente : on attend assez de joueurs
            self.start_if_ready()
            return False

        if self.round_ends_at is None:
            return False

        if timezone.now() < self.round_ends_at:
            return False

        with transaction.atomic():
            game = Game.objects.select_for_update().get(pk=self.pk)
            if game.finished or timezone.now() < game.round_ends_at:
                self.refresh_from_db()  # un autre processus l'a déjà fait
                return False

            # 1. Gagnant du round : le plus de votes, sans égalité
            rows = list(
                game.ballots.values("target")
                .annotate(total=Count("id"))
                .order_by("-total")[:2]
            )
            game.last_winner = ""
            if rows and (len(rows) == 1 or rows[0]["total"] > rows[1]["total"]):
                winner = RandomName.objects.select_related("user").get(pk=rows[0]["target"])
                if winner.user_id:   # si c'est une IA la plus votée, personne ne marque
                    score, _ = Score.objects.get_or_create(game=game, user=winner.user)
                    Score.objects.filter(pk=score.pk).update(points=F("points") + 1)
                game.last_winner = winner.name

            # 2. On efface les messages et les votes du round
            game.messages.all().delete()
            game.ballots.all().delete()

            # 3. Round suivant, ou fin de partie
            if game.round_number >= game.post.rounds:
                game.finished = True
                game.finished_at = timezone.now()
                game.round_ends_at = None
            else:
                game.round_number += 1
                game.round_ends_at = timezone.now() + timedelta(seconds=self.post.round_time)
            game.save()

            if game.finished:
                game.archive_results()

        self.refresh_from_db()
        return True


class RandomName(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="players")
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE)  # vide pour une IA
    agent = models.CharField(max_length=30, blank=True)                               # "AI_Groq", "AI_Local"
    name = models.CharField(max_length=20)
    round = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["game", "user", "round"], name="unique_alias_per_round"),
            models.UniqueConstraint(fields=["game", "round", "name"], name="unique_name_per_round"),
        ]

    @classmethod
    def for_user(cls, game, user):
        """Alias du joueur pour le round en cours (créé à la première demande)."""
        rnd = game.round_number
        existing = cls.objects.filter(game=game, user=user, round=rnd).first()
        if existing:
            return existing
        while True:  # on retire tant que le nom est déjà pris dans ce round
            name = random_name(8)
            if not cls.objects.filter(game=game, round=rnd, name=name).exists():
                return cls.objects.create(game=game, user=user, round=rnd, name=name)

    @classmethod
    def for_agent(cls, game, agent):
        """Alias anonyme de l'IA pour le round en cours : elle ressemble à un joueur."""
        rnd = game.round_number
        existing = cls.objects.filter(game=game, round=rnd, agent=agent).first()
        if existing:
            return existing
        while True:
            name = random_name(8)
            if not cls.objects.filter(game=game, round=rnd, name=name).exists():
                return cls.objects.create(game=game, round=rnd, name=name, agent=agent, user=None)

    def __str__(self):
        return f"{self.name} (round {self.round})"


class Score(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="scores")
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    points = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["game", "user"], name="one_score_per_player"),
        ]


class GamePlayer(models.Model):
    """Présence d'un joueur sur la page de la partie (mise à jour à chaque requête)."""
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


class GameResult(models.Model):
    """Historique des parties terminées : survit à la suppression du Post et du Game."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="results")
    post_title = models.CharField(max_length=100)
    points = models.PositiveIntegerField(default=0)
    rank = models.PositiveIntegerField(default=1)
    won = models.BooleanField(default=False)
    players = models.PositiveIntegerField(default=0)
    rounds = models.PositiveIntegerField(default=0)
    finished_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["finished_at"]


class Message(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="messages")
    author_message = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE)
    agent = models.CharField(max_length=30, blank=True)  # "AI_Groq", "AI_Local" ou vide
    alias = models.CharField(max_length=20, blank=True)
    message = models.TextField()
    time_sent = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["time_sent"]

    @property
    def display_name(self):
        return self.alias or self.agent or "Anonyme"   # l'alias d'abord : l'IA reste anonyme

    def clean(self):
        limit = self.game.post.messages_size
        if len(self.message) > limit:
            raise ValidationError(f"Message trop long (max {limit} caractères).")

    def __str__(self):
        return f"{self.display_name}: {self.message[:30]}"


class Vote(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="ballots")
    voter = models.ForeignKey(User, on_delete=models.CASCADE)
    target = models.ForeignKey(RandomName, on_delete=models.CASCADE, related_name="received_votes")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["game", "voter"], name="one_vote_per_player"),
        ]