from django.urls import path
from . import views
from .views import PostListView, PostDetailView, PostCreateView, PostUpdateView, PostDeleteView, PlayGameView, VoteView, GameStateView, UserStatsView, GraphAllView

urlpatterns = [
    path('', PostListView.as_view(), name='blog-home'),
    path('chat/', views.message_64, name='chat'),
    path('post/<int:pk>/', PostDetailView.as_view(), name='post-detail'),
    path('post/<int:pk>/play/', PlayGameView.as_view(), name='post-play'),
    path("post/<int:pk>/vote/", VoteView.as_view(), name='game-vote'),
    path("post/<int:pk>/state/", GameStateView.as_view(), name='game-state'),
    path("user/<str:username>/stats/", UserStatsView.as_view(), name="user-stats"),
    path("stats/", GraphAllView.as_view(), name="graph-all"),

    path('post/new/', PostCreateView.as_view(), name='post-create'),
    path('post/<int:pk>/update/', PostUpdateView.as_view(), name='post-update'),
    path('post/<int:pk>/delete/', PostDeleteView.as_view(), name='post-delete'),
    path('about/', views.about, name='blog-about'),
]

