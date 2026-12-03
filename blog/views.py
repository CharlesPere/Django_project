import base64

import requests
from django import forms
from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views import View
from django.views.generic import (
    CreateView, DeleteView, DetailView, ListView, TemplateView, UpdateView,
)
from django.views.generic.edit import FormMixin

from . import llm
from .forms import MessageForm
from .models import Game, GamePlayer, GameResult, Message, Post, RandomName, Vote


def base(request):
    context = {"posts": Post.objects.all()}
    return render(request, "blog/home.html", context)


def user_count(request):
    return {"user_count": User.objects.count()}


class PostListView(ListView):
    model = Post
    template_name = "blog/home.html"
    context_object_name = "posts"
    ordering = ["-date_posted"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["games_count"] = Post.objects.count()
        context["users_count"] = User.objects.count()
        return context


class PostDetailView(DetailView):
    model = Post


class PostCreateView(LoginRequiredMixin, CreateView):
    model = Post
    fields = ["title", "content", "rounds", "round_time", "messages_size", "cooldown_messages", "min_players", "allow_agents"]
    template_name = "blog/post_form.html"

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["rounds"].label = "Number of Rounds"
        form.fields['round_time'].label = "Time per round (seconds)"
        form.fields["messages_size"].label = "Messages size (characters)"
        form.fields["cooldown_messages"].label = "Cooldown messages (seconds)"
        form.fields["min_players"].label = "Minimum players"
        form.fields["allow_agents"].label = "Allow AI agents"
        form.fields["content"].widget = forms.Textarea(attrs={"rows": 3})
        return form

    def form_valid(self, form):
        form.instance.author = self.request.user
        return super().form_valid(form)


class PostUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    model = Post
    fields = ["title", "content", "rounds", "round_time","messages_size", "cooldown_messages", "min_players", "allow_agents"]

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["rounds"].label = "Number of Rounds"
        form.fields['round_time'].label = "Time per round (seconds)"
        form.fields["messages_size"].label = "Messages size (characters)"
        form.fields["cooldown_messages"].label = "Cooldown messages (seconds)"
        form.fields["min_players"].label = "Minimum players"
        form.fields["allow_agents"].label = "Allow AI agents"
        form.fields["content"].widget = forms.Textarea(attrs={"rows": 3})
        return form

    def form_valid(self, form):
        form.instance.author = self.request.user
        return super().form_valid(form)

    def test_func(self):
        return self.request.user == self.get_object().author


class PostDeleteView(LoginRequiredMixin, UserPassesTestMixin, DeleteView):
    model = Post
    success_url = "/"

    def test_func(self):
        return self.request.user == self.get_object().author


# ---------------------------------------------------------------- jeu

def build_players(game, extra_alias=None):
    """Alias du round en cours : ceux qui ont écrit, plus l'alias demandé (le tien)."""
    aliases = set(game.messages.exclude(alias="").values_list("alias", flat=True))
    if extra_alias:
        aliases.add(extra_alias)
    return [{"alias": a} for a in sorted(aliases)]


def user_can_vote(game, user):
    return game.messages.filter(author_message=user).exists()


def current_vote_name(game, user):
    vote = Vote.objects.filter(game=game, voter=user).select_related("target").first()
    return vote.target.name if vote else ""


class PlayGameView(LoginRequiredMixin, FormMixin, DetailView):
    model = Game
    form_class = MessageForm
    template_name = "blog/game_details.html"

    def get_object(self, queryset=None):
        post = get_object_or_404(Post, pk=self.kwargs["pk"])
        game, _ = Game.objects.get_or_create(post=post)
        GamePlayer.touch(game, self.request.user)   # présence, avant le test de démarrage
        game.resolve_if_due()
        if game.delete_if_expired():
            raise Http404("This game has ended and was deleted.")
        return game

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        player = RandomName.for_user(self.object, self.request.user)
        kwargs["instance"] = Message(
            game=self.object,
            author_message=self.request.user,
            alias=player.name,
        )
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        alias = RandomName.for_user(self.object, self.request.user).name
        last = self.object.messages.order_by("-time_sent")[:50]
        context["chat_messages"] = list(reversed(last))
        context["post"] = self.object.post
        context["game"] = self.object
        context["display_alias"] = alias
        context["players"] = build_players(self.object, alias)
        context["can_vote"] = (
            self.object.started
            and not self.object.finished
            and user_can_vote(self.object, self.request.user)
        )
        context["players_on"] = self.object.players_online()
        context["my_vote"] = current_vote_name(self.object, self.request.user)
        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not self.object.started:
            return JsonResponse({"ok": False, "error": "Waiting for more players."}, status=403)
        if self.object.finished:
            return JsonResponse({"ok": False, "error": "The game is over."}, status=403)
        form = self.get_form()
        if form.is_valid():
            return self.form_valid(form)
        return self.form_invalid(form)

    def _is_ajax(self):
        return self.request.headers.get("X-Requested-With") == "XMLHttpRequest"

    def form_valid(self, form):
        form.save()
        agent = form.cleaned_data.get("ia")
        if agent and self.object.post.allow_agents:
            ai = RandomName.for_agent(self.object, agent)
            text = llm.reply(self.object, agent, ai.name)
            if text:
                Message.objects.create(
                    game=self.object,
                    agent=agent,
                    alias=ai.name,
                    message=text,
                )
        if self._is_ajax():
            return self._chat_response()
        return redirect(self.request.path)

    def form_invalid(self, form):
        if self._is_ajax():
            errors = form.errors.get("message") or form.non_field_errors()
            return JsonResponse({"ok": False, "error": " ".join(errors)}, status=400)
        return super().form_invalid(form)

    def _chat_response(self):
        alias = RandomName.for_user(self.object, self.request.user).name
        last = self.object.messages.order_by("-time_sent")[:50]
        chat_html = render_to_string(
            "blog/chat_messages.html",
            {"chat_messages": list(reversed(last)), "post": self.object.post},
            request=self.request,
        )
        players_html = render_to_string(
            "blog/players_vote.html",
            {
                "players": build_players(self.object, alias),
                "post": self.object.post,
                "display_alias": alias,
                "can_vote": True,  # il vient d'envoyer un message
                "my_vote": current_vote_name(self.object, self.request.user),
            },
            request=self.request,
        )
        return JsonResponse({"ok": True, "html": chat_html, "players_html": players_html})


class VoteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        game = get_object_or_404(Game, post_id=pk)
        game.resolve_if_due()
        if game.delete_if_expired():
            return JsonResponse({"deleted": True})

        if not game.started:
            return JsonResponse({"ok": False, "error": "Waiting for more players."}, status=403)
        if game.finished:
            return JsonResponse({"ok": False, "error": "The game is over."}, status=403)

        if not user_can_vote(game, request.user):
            return JsonResponse({"ok": False, "error": "Send a message to vote."}, status=403)

        target = get_object_or_404(
            RandomName,
            game=game,
            round=game.round_number,
            name=request.POST.get("alias", ""),
        )
        if target.user_id == request.user.id:
            return JsonResponse({"ok": False, "error": "You can't vote for yourself."}, status=400)

        # Dernier choix = vote final, comptabilisé à la fin du round
        Vote.objects.update_or_create(game=game, voter=request.user, defaults={"target": target})
        return JsonResponse({"ok": True})


class GameStateView(LoginRequiredMixin, View):
    def get(self, request, pk):
        game = get_object_or_404(Game, post_id=pk)
        GamePlayer.touch(game, request.user)   # le polling maintient la présence
        game.resolve_if_due()
        if game.delete_if_expired():
            return JsonResponse({"deleted": True})

        scores = []
        if game.finished:
            scores = [
                {"name": s.user.username, "score": s.points}
                for s in game.scores.select_related("user").order_by("-points", "user__username")
            ]
        return JsonResponse({
            "started": game.started,
            "players_on": game.players_online(),
            "min_players": game.post.min_players,
            "round": game.round_number,
            "total_rounds": game.post.rounds,
            "seconds_left": game.seconds_left(),
            "finished": game.finished,
            "delete_in": game.seconds_before_delete(),
            "last_winner": game.last_winner,
            "scores": scores,
        })


# ---------------------------------------------------------------- chat externe

def message_64(request):
    resultat = None

    if request.method == "GET":
        message = request.GET.get("message", "")

        message64 = base64.b64encode(message.encode("utf-8")).decode("ascii")

        params = {
            "uid": settings.HELB_CHAT_UID,
            "key": settings.HELB_CHAT_KEY,
            "message": message64,
        }

        try:
            requests.get(
                "https://helbplays2627.alwaysdata.net/chat.php",
                params=params,
                timeout=10,
            )
        except requests.RequestException as e:
            resultat = f"Erreur : {e}"

    return render(
        request,
        "blog/pokeClash_form.html",
        {"resultat": resultat},
    )


# ---------------------------------------------------------------- statistiques

class UserStatsView(LoginRequiredMixin, View):
    def get(self, request, username):
        user = get_object_or_404(User, username=username)
        games, wins = [], 0
        for r in user.results.order_by("finished_at"):
            wins += r.won
            games.append({
                "title": r.post_title,
                "date": r.finished_at.strftime("%d/%m/%Y"),
                "points": r.points,
                "rank": r.rank,
                "players": r.players,
                "won": r.won,
                "cumulative_wins": wins,
            })
        return JsonResponse({"total_games": len(games), "wins": wins, "games": games})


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


def about(request):
    return render(request, "blog/about.html", {"title": "About"})