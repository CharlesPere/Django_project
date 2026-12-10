from django.urls import path

from . import views

urlpatterns = [
    path("", views.PostListView.as_view(), name="blog-home"),
    
    path("post/new/", views.PostCreateView.as_view(), name="post-create"),
    path("post/<int:pk>/", views.PostDetailView.as_view(), name="post-detail"),
    path("post/<int:pk>/update/", views.PostUpdateView.as_view(), name="post-update"),
    path("post/<int:pk>/delete/", views.PostDeleteView.as_view(), name="post-delete"),
    path("post/<int:pk>/play/", views.PlayGameView.as_view(), name="post-play"),
    path("post/<int:pk>/vote/", views.VoteView.as_view(), name="game-vote"),
    path("post/<int:pk>/state/", views.GameStateView.as_view(), name="game-state"),
    path("post/<int:pk>/recap/", views.GameRecapView.as_view(), name="game-recap"),
    path("user/<str:username>/stats/", views.UserStatsView.as_view(), name="user-stats"),
    
    path("finished/", views.FinishedGamesView.as_view(), name="finished-games"),
    path("stats/", views.GraphAllView.as_view(), name="graph-all"),
    path('chat/', views.message_64, name='chat'),
    path("about/", views.about, name="blog-about"),
]
