"""Code that is identical in every BFS Gym microservice.

Each service installs this package (``bfs-shared``) as a path dependency and imports it as
``shared``. Anything specific to one service stays in that service's own ``app`` package.
"""
