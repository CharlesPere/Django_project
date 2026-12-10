# Code écrit avec l'aide d'un LLM (Claude, Anthropic), relu et adapté.
from collections import defaultdict

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views import View
from django.views.generic import (
    CreateView, DeleteView, DetailView, ListView, TemplateView, UpdateView,
)
from django.views.generic.edit import FormMixin

from .forms import MessageForm, PostForm
from .models import Game, GamePlayer, GameResult, Message, Post, RandomName, Vote

import base64
import requests
import webbrowser
from my_django import settings


CHAT_HISTORY = 50   # nombre de messages affichés dans le chat

HELB_SITE_URL = "https://helbplays2627.alwaysdata.net/"
HELB_CHAT_URL = HELB_SITE_URL + "chat.php"


# ---------------------------------------------------------------- parties (CRUD)

class PostListView(ListView):
    """Accueil : parties non terminées, les plus actives (plus de joueurs) d'abord."""
    model = Post
    template_name = "blog/home.html"
    context_object_name = "posts"

    def get_queryset(self):
        return (
            Post.objects.filter(game__finished=False)
            .annotate(players_count=Count("game__presences"))
            .order_by("-players_count", "-date_posted")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["users_count"] = User.objects.count()
        return context


class FinishedGamesView(ListView):
    """Parties terminées, les plus récentes d'abord."""
    template_name = "blog/finished_games.html"
    context_object_name = "games"

    def get_queryset(self):
        return (
            Game.objects.filter(finished=True)
            .select_related("post", "winner")
            .order_by("-finished_at")
        )


class PostDetailView(DetailView):
    model = Post


class PostCreateView(LoginRequiredMixin, CreateView):
    model = Post
    form_class = PostForm

    def form_valid(self, form):
        form.instance.author = self.request.user
        response = super().form_valid(form)
        Game.objects.create(post=self.object)   # chaque partie a son état de jeu
        return response


class PostUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    model = Post
    form_class = PostForm

    def test_func(self):
        return self.request.user == self.get_object().author


class PostDeleteView(LoginRequiredMixin, UserPassesTestMixin, DeleteView):
    model = Post
    success_url = "/"

    def test_func(self):
        return self.request.user == self.get_object().author


# ---------------------------------------------------------------- jeu

def user_can_vote(game, user):
    """Seul un joueur qui a écrit pendant le round peut voter (sinon abstentionniste)."""
    return game.started and not game.finished and \
        game.current_messages().filter(author_message=user).exists()


def game_context(game, user):
    """Contexte commun à la page de jeu et aux mises à jour AJAX."""
    alias = RandomName.for_user(game, user).name
    last = game.current_messages().order_by("-time_sent")[:CHAT_HISTORY]
    aliases = set(game.current_messages().values_list("alias", flat=True))
    aliases.add(alias)
    vote = Vote.objects.filter(game=game, voter=user).select_related("target").first()
    return {
        "game": game,
        "post": game.post,
        "display_alias": alias,
        "chat_messages": list(last)[::-1],   # du plus ancien au plus récent
        "players": sorted(aliases),   # on peut voter pour ceux qui ont écrit
        "can_vote": user_can_vote(game, user),
        "my_vote": vote.target.name if vote else "",
    }


def live_html(request, game):
    """HTML du chat et de la liste de vote, renvoyé au navigateur en AJAX."""
    context = game_context(game, request.user)
    return {
        "chat_html": render_to_string("blog/chat_messages.html", context, request=request),
        "players_html": render_to_string("blog/players_vote.html", context, request=request),
    }


def last_round_text(game):
    last = game.round_results.last()
    if last is None:
        return ""
    if last.winner_alias:
        return f"Round {last.number} won by {last.winner_alias}"
    return f"Round {last.number}: no winner (tie)"


class PlayGameView(LoginRequiredMixin, FormMixin, DetailView):
    model = Game
    form_class = MessageForm
    template_name = "blog/game_details.html"

    def get_object(self, queryset=None):
        game = get_object_or_404(Game, post_id=self.kwargs["pk"])
        if not game.finished:
            GamePlayer.touch(game, self.request.user)   # rejoindre la partie
            game.resolve_if_due()
        return game

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if self.object.finished:
            return redirect("game-recap", pk=self.object.post_id)
        return self.render_to_response(self.get_context_data())

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        game = self.object
        kwargs["instance"] = Message(
            game=game,
            author_message=self.request.user,
            alias=RandomName.for_user(game, self.request.user).name,
            round=game.round_number,
        )
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(game_context(self.object, self.request.user))
        context["players_on"] = self.object.players_online()
        return context

    def post(self, request, *args, **kwargs):
        """Envoi d'un message (toujours en AJAX)."""
        self.object = self.get_object()
        error = self.send_error()
        if error:
            return JsonResponse({"ok": False, "error": error}, status=403)

        form = self.get_form()
        if not form.is_valid():
            errors = form.errors.get("message") or form.non_field_errors()
            return JsonResponse({"ok": False, "error": " ".join(errors)}, status=400)

        form.save()
        return JsonResponse({"ok": True, **live_html(request, self.object)})

    def send_error(self):
        """Raison pour laquelle le joueur ne peut pas écrire maintenant (None si OK)."""
        game = self.object
        if not game.started:
            return "Waiting for more players."
        if game.finished:
            return "The game is over."
        wait = game.cooldown_left(self.request.user)
        if wait:
            return f"Cooldown: wait {wait}s before sending another message."
        return None


class VoteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        game = get_object_or_404(Game, post_id=pk)
        game.resolve_if_due()
        if not user_can_vote(game, request.user):
            return JsonResponse({"ok": False, "error": "Send a message in this round to vote."}, status=403)

        target = get_object_or_404(
            RandomName, game=game, round=game.round_number, name=request.POST.get("alias", "")
        )
        if target.user_id == request.user.id:
            return JsonResponse({"ok": False, "error": "You can't vote for yourself."}, status=400)

        # Le dernier choix remplace le précédent ; décompte à la fin du round
        Vote.objects.update_or_create(game=game, voter=request.user, defaults={"target": target})
        return JsonResponse({"ok": True})


class GameStateView(LoginRequiredMixin, View):
    """Interrogé toutes les 2 s par la page de jeu (chat en temps réel, chrono, classement)."""

    def get(self, request, pk):
        game = get_object_or_404(Game, post_id=pk)
        if not game.finished:
            GamePlayer.touch(game, request.user)   # le polling maintient la présence
            game.resolve_if_due()

        data = {
            "started": game.started,
            "finished": game.finished,
            "players_on": game.players_online(),
            "min_players": game.post.min_players,
            "round": game.round_number,
            "seconds_left": game.seconds_left(),
            "last_round": last_round_text(game),
            "ranking": [
                {"name": row["user"].username, "points": row["points"]} for row in game.ranking()
            ],
        }
        if game.started and not game.finished:
            data.update(live_html(request, game))
        return JsonResponse(data)


class GameRecapView(LoginRequiredMixin, DetailView):
    """Récapitulatif d'une partie terminée : messages, gagnant de chaque round, classement."""
    model = Game
    template_name = "blog/game_recap.html"

    def get_object(self, queryset=None):
        return get_object_or_404(Game, post_id=self.kwargs["pk"])

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not self.object.finished:
            return redirect("post-play", pk=self.object.post_id)
        return self.render_to_response(self.get_context_data())

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        game = self.object
        results = list(game.round_results.select_related("winner"))

        messages_by_round = defaultdict(list)
        for msg in game.messages.all():
            messages_by_round[msg.round].append(msg)

        ranking = game.ranking()
        for row in ranking:   # points gagnés à chaque round (1 au gagnant, 0 sinon)
            row["per_round"] = [1 if r.winner_id == row["user"].id else 0 for r in results]

        context["post"] = game.post
        context["rounds"] = [{"result": r, "messages": messages_by_round[r.number]} for r in results]
        context["ranking"] = ranking
        return context


# ---------------------------------------------------------------- statistiques

class UserStatsView(LoginRequiredMixin, View):
    """Parties jouées et gagnées par jour (graphique de la page de profil)."""
    
    def get(self, request, username):
        user = get_object_or_404(User, username=username)
        rows = (
            user.results.annotate(day=TruncDate("game__finished_at"))
            .values("day")
            .annotate(played=Count("id"), won=Count("id", filter=Q(won=True)))
            .order_by("day")
        )
        return JsonResponse({
            "days": [row["day"].strftime("%d/%m/%Y") for row in rows],
            "played": [row["played"] for row in rows],
            "won": [row["won"] for row in rows],
        })


class GraphAllView(LoginRequiredMixin, TemplateView):
    template_name = "blog/graph_all.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        rows = (
            GameResult.objects.values("user__id", "user__username")
            .annotate(wins=Count("id", filter=Q(won=True)), games=Count("id"))
            .order_by("-wins", "user__username")
        )
        context["players"] = [
            {
                "name": r["user__username"],
                "wins": r["wins"],
                "games": r["games"],
                # couleur stable par joueur, bien répartie sur le cercle des teintes
                "color": f"hsl({int(r['user__id'] * 137.508) % 360}, 70%, 55%)",
            }
            for r in rows
        ]
        return context
        
#---------------------------------- extension


def envoyer_message_chat(message):
    """Encode le message en base64 et l'envoie au chat. Renvoie un texte de résultat."""
    message64 = base64.b64encode(message.encode("utf-8")).decode("ascii")
    params = {
        "uid": settings.HELB_CHAT_UID,
        "key": settings.HELB_CHAT_KEY,
        "message": message64,
    }
    try:
        reponse = requests.get(HELB_CHAT_URL, params=params, timeout=10)
        reponse.raise_for_status()
    except requests.RequestException as e:
        return f"Erreur : {e}"
    return "Message sent !"


def message_64(request):
    resultat = None

    if "blue_sky" in request.GET:                 # bouton "Blue sky"
        resultat = envoyer_message_chat("blue sky")

    elif "message" in request.GET:                # bouton "Envoyer"
        message = request.GET.get("message", "").strip()
        if message:
            resultat = envoyer_message_chat(message)
        else:
            resultat = "The message is empty."

    # sinon : simple affichage de la page, on n'envoie rien

    return render(
        request,
        "blog/pokeClash_form.html",
        {"resultat": resultat, "site_url": HELB_SITE_URL},
    )

#----------------------------------

def about(request):
    return render(request, "blog/about.html", {"title": "About"})
