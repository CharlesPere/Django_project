from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from .forms import UserRegisterForm, UserUpdateForm, ProfileUpdateForm
from django.contrib.auth.models import User
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import DetailView
from blog.models import Game, RandomName


def register(request):
    if request.method == 'POST':
        form = UserRegisterForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(request, 'Your account has been created! You are now able to login')
            return redirect('login')
    else:
        form = UserRegisterForm()
    return render(request, 'users/register.html', {'form': form})


@login_required
def user_profile(request, username):
    profile_user = get_object_or_404(User, username=username)
    is_owner = request.user == profile_user

    u_form = None
    p_form = None

    if is_owner:
        if request.method == 'POST':
            u_form = UserUpdateForm(request.POST, instance=request.user)
            p_form = ProfileUpdateForm(
                request.POST, request.FILES, instance=request.user.profile
            )
            if u_form.is_valid() and p_form.is_valid():
                u_form.save()
                p_form.save()
                messages.success(request, 'Your account has been updated!')
                return redirect('user-profile', username=request.user.username)
        else:
            u_form = UserUpdateForm(instance=request.user)
            p_form = ProfileUpdateForm(instance=request.user.profile)

    context = {
        'profile_user': profile_user,
        'u_form': u_form,
        'p_form': p_form,
    }
    return render(request, 'users/profile.html', context)


class PlayerProfileView(LoginRequiredMixin, DetailView):
    template_name = "users/player_profile.html"
    context_object_name = "player"

    def get_object(self, queryset=None):
        game = get_object_or_404(Game, post_id=self.kwargs["pk"])
        return get_object_or_404(
            RandomName, game=game, round=game.round_number, name=self.kwargs["alias"]
        )