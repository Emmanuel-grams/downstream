"""Automatic connections: how many to start with, and finding the best number on links of every kind."""

import random
import time
import unittest

from downstream.engine import Status
from downstream.engine.tuner import FAST, MB, MOST, STEPS, UNKNOWN_SPEED, Host, Network, Tuner, step_from

from .fake_server import payload
from .test_engine import EngineTestCase


class StepTests(unittest.TestCase):
    def test_steps(self):
        self.assertEqual([step_from(n, 1) for n in (1, 2, 4, 5, 8, 24, 32, 40)], [2, 3, 6, 6, 12, 32, 32, 32])
        self.assertEqual([step_from(n, 2) for n in (1, 8, 24)], [3, 16, 32])
        self.assertEqual([step_from(n, -1) for n in (32, 12, 5, 2, 1)], [24, 8, 4, 1, 1])


class RecommendTests(unittest.TestCase):
    def recommend(self, net=None, size=2000 * MB, resumable=True, host="a.example", now=100.0, limit=0):
        return (net or Network()).recommend(host, size, resumable, 1024 * 1024, now, limit)

    def test_by_the_file(self):
        self.assertEqual(self.recommend(), UNKNOWN_SPEED)
        self.assertEqual(self.recommend(resumable=False), 1, "one, where the server can't send parts")
        self.assertEqual(self.recommend(size=None), 1)
        self.assertEqual(self.recommend(size=0), 1)
        self.assertEqual(self.recommend(size=1000), 1, "a file smaller than one piece")
        self.assertEqual(self.recommend(size=3 * MB), 3)

    def test_by_the_network(self):
        starts = [self.recommend(Network(speed)) for speed in (0.5 * MB, 2 * MB, 10 * MB, 40 * MB, 200 * MB)]
        self.assertEqual(starts, [2, 4, 6, 8, FAST], "the faster it is, the more")
        self.assertEqual(self.recommend(Network(200 * MB), limit=MB // 2), 2, "a speed limit is how fast it can be")
        self.assertEqual(self.recommend(limit=MB // 2), 2)
        self.assertEqual(self.recommend(Network(200 * MB), size=100 * MB), 4, "done in a moment anyway")

    def test_by_the_server(self):
        net = Network(40 * MB)
        net.host("a.example").best = 16
        self.assertEqual(self.recommend(net), 16)
        self.assertEqual(self.recommend(net, host="b.example"), 8, "another server")
        net.host("a.example").refused(2, 100.0)
        self.assertEqual(self.recommend(net, now=101.0), 2, "no more than it allowed")
        net.host("b.example").refused(1, 100.0)
        self.assertEqual(self.recommend(net, host="b.example", now=101.0), 1)
        self.assertEqual(self.recommend(net, host="b.example", now=200.0), 8, "for a while")

    def test_a_server_that_keeps_refusing_is_left_alone_longer(self):
        host, waits = Host(), []
        for _ in range(8):
            host.refused(2, 0.0)
            waits.append(host.until)
        self.assertEqual(waits[:3], [60, 120, 240])
        self.assertEqual(waits[-1], 1800)
        self.assertEqual((host.allowed(10.0), host.allowed(5000.0)), (2, MOST))
        host.refused(0, 0.0)
        self.assertEqual(host.limit, 1, "never none at all")

    def test_hosts_are_not_kept_forever(self):
        net = Network()
        for i in range(Network.MAX_HOSTS + 50):
            net.host(f"h{i}")
        self.assertEqual(len(net.hosts), Network.MAX_HOSTS)
        self.assertIn(f"h{Network.MAX_HOSTS + 49}", net.hosts)


class NetworkSpeedTests(unittest.TestCase):
    def run_at(self, net, speed, seconds, start=0.0, group=frozenset("a"), limited=False, received=0):
        now = start
        while now < start + seconds:
            net.observe(now, int(received), group, limited)
            now += 0.5
            received += speed * 0.5
        return now, received

    def test_the_fastest_lately(self):
        net = Network()
        now, got = self.run_at(net, 10 * MB, 20)
        self.assertAlmostEqual(net.speed / MB, 10, places=1)
        self.run_at(net, 1 * MB, 60, start=now, received=got)
        self.assertGreater(net.speed, 9 * MB, "one slow server doesn't make the network slow")
        net = Network(50 * MB)
        self.run_at(net, 2 * MB, 3 * 3600)
        self.assertLess(net.speed, 3 * MB, "but hours of it do")

    def test_not_what_a_limit_allows(self):
        net = Network(50 * MB)
        self.run_at(net, 1 * MB, 3600, limited=True)
        self.assertEqual(net.speed, 50 * MB)
        self.run_at(net, 0, 3600, group=frozenset())
        self.assertEqual(net.speed, 50 * MB, "nor nothing downloading")

    def test_downloads_coming_and_going(self):
        net = Network()
        net.observe(0, 0, frozenset("a"), False)
        net.observe(4, 900 * MB, frozenset("ab"), False)  # (b had 900 MB already)
        net.observe(5, 900 * MB, frozenset("ab"), False)
        self.assertEqual(net.speed, 0, "not taken for speed")


class Link:
    """A server and an internet connection: `each` bytes/s at most for a connection, `total` for all of them."""

    def __init__(self, each=MOST * 1000 * MB, total=100 * MB, allowed=MOST, noise=0.0, seed=1):
        self.each, self.total, self.allowed, self.noise = each, total, allowed, noise
        self.random = random.Random(seed)

    def speed(self, n):
        return min(self.each * n, self.total) * (1 + self.random.uniform(-self.noise, self.noise))


class Simulation:
    """Downloads (each with its tuner) going through a link, a quarter of a second at a time."""

    def __init__(self, link, downloads=1, speed=0.0, start=None):
        self.link, self.network, self.now, self.received = link, Network(speed), 1000.0, 0
        self.tuners = []
        for i in range(downloads):
            name = f"h{i}" if downloads > 1 else "h"
            first = start or self.network.recommend(name, 10 ** 12, True, MB, self.now)
            self.tuners.append(Tuner(self.network, self.network.host(name), first, self.now))
        self.most = 0

    def run(self, seconds, steady=True):
        counts = []
        for _ in range(int(seconds * 4)):
            for t in self.tuners:
                if t.n > self.link.allowed:
                    t.refused(self.link.allowed, self.now)
            counts = [t.n for t in self.tuners]
            self.most = max(self.most, sum(counts))
            self.received += int(self.link.speed(sum(counts)) / 4)
            self.now += 0.25
            for t, n in zip(self.tuners, counts):
                t.tick(self.now, self.received, frozenset("x"), n, steady=steady)
        return counts


class TunerTests(unittest.TestCase):
    def test_a_server_that_limits_each_connection(self):
        sim = Simulation(Link(each=1 * MB, total=100 * MB))
        self.assertEqual(sim.run(40), [32], "every one counts")
        sim = Simulation(Link(each=5 * MB, total=50 * MB))  # ten are enough
        n = sim.run(40)[0]
        self.assertIn(n, (8, 12), "about as many as fill the connection")
        self.assertGreaterEqual(sim.link.speed(n), 40 * MB)

    def test_one_connection_fills_it(self):
        for speed in (0.0, 200 * MB):  # (whatever it started with)
            with self.subTest(speed):
                sim = Simulation(Link(total=20 * MB), speed=speed)
                self.assertEqual(sim.run(60), [2], "no more than are any use")

    def test_noisy_connections(self):
        for seed in range(20):
            with self.subTest(seed):
                sim = Simulation(Link(each=3 * MB, total=30 * MB, noise=0.4, seed=seed), speed=30 * MB)
                n = sim.run(60)[0]
                self.assertGreaterEqual(min(3 * n, 30), 20, f"most of the speed there is ({n})")

    def test_a_server_that_refuses_more(self):
        sim = Simulation(Link(each=1 * MB, total=100 * MB, allowed=3))
        self.assertEqual(sim.run(50), [3])
        refusals = sim.network.hosts["h"].refusals
        self.assertEqual(sim.run(8), [3])
        self.assertLessEqual(sim.network.hosts["h"].refusals, refusals + 1, "not asked again and again")
        before = sim.network.hosts["h"].refusals
        sim.run(3600)
        self.assertLessEqual(sim.network.hosts["h"].refusals, before + 10, "a few times in an hour")
        sim.link.allowed = MOST
        self.assertEqual(sim.run(3600), [32], "it finds out when the server changes its mind")

    def test_a_server_that_allows_one(self):
        sim = Simulation(Link(each=2 * MB, allowed=1))
        self.assertEqual(sim.run(20), [1])

    def test_the_connection_changes(self):
        link = Link(each=2 * MB, total=8 * MB)
        sim = Simulation(link)
        self.assertEqual(sim.run(40), [4])
        link.total = 48 * MB  # much faster: but not for four connections, until it looks again
        self.assertEqual(sim.run(200), [24])
        link.total = 3 * MB  # and much slower
        self.assertLessEqual(sim.run(40)[0], 4, "fewer do for a slow one")

    def test_settled_numbers_are_kept_to(self):
        sim = Simulation(Link(each=5 * MB, total=20 * MB))
        sim.run(40)
        changes, n = 0, sim.tuners[0].n
        for _ in range(60):
            sim.run(10)
            changes += sim.tuners[0].n != n
            n = sim.tuners[0].n
        self.assertLess(changes, 20, "in ten minutes")
        self.assertEqual(sim.tuners[0].n, 4)

    def test_stalls_and_limits_say_nothing(self):
        sim = Simulation(Link(total=0), start=4)
        self.assertEqual(sim.run(120), [4], "nothing arriving at all")
        sim = Simulation(Link(each=MB), start=4)
        self.assertEqual(sim.run(120, steady=False), [4], "a speed limit, or nearly done")
        sim = Simulation(Link(each=MB), start=4)
        sim.run(4)
        self.assertEqual(sim.tuners[0].trial, "up")
        sim.run(1, steady=False)
        self.assertEqual((sim.tuners[0].trial, sim.tuners[0].n), ("", 4), "what it was trying is dropped")

    def test_several_downloads_share_a_connection(self):
        sim = Simulation(Link(each=100 * MB, total=20 * MB), downloads=3)
        counts = sim.run(200)
        self.assertLessEqual(max(counts), 4, f"they don't outbid each other: {counts}")
        self.assertLessEqual(sim.most, 3 * UNKNOWN_SPEED + 4)
        sim = Simulation(Link(each=1 * MB, total=30 * MB), downloads=3)
        counts = sim.run(300)
        self.assertGreaterEqual(sum(counts), 24, f"and together they fill it: {counts}")

    def test_one_at_a_time(self):
        net = Network()
        a, b = (Tuner(net, net.host(h), 4, 0.0) for h in "ab")
        self.assertTrue(net.take_turn(a, 0.0))
        self.assertFalse(net.take_turn(b, 1.0))
        self.assertTrue(net.take_turn(a, 2.0), "still its own")
        a.stop()
        self.assertTrue(net.take_turn(b, 3.0))
        a.stop()
        self.assertFalse(net.take_turn(a, 4.0), "only its own turn is given up")
        self.assertTrue(net.take_turn(a, 60.0), "a turn runs out, if its download hangs")

    def test_connections_that_never_open(self):
        net = Network()
        t = Tuner(net, net.host("h"), 4, 0.0)
        now, received = 0.0, 0
        for _ in range(400):
            now, received = now + 0.25, received + MB
            t.tick(now, received, frozenset("x"), min(t.n, 4), steady=True)
        self.assertLessEqual(t.n, 4)
        self.assertTrue(t.settled)

    def test_it_always_has_some(self):
        rnd = random.Random(5)
        for seed in range(30):
            link = Link(each=2 * MB, total=10 * MB, noise=0.5, seed=seed)
            sim = Simulation(link, downloads=rnd.randint(1, 3))
            for _ in range(60):
                link.total, link.allowed = rnd.choice((0, MB, 10 * MB, 500 * MB)), rnd.choice((1, 2, 5, MOST))
                for n in sim.run(5, steady=rnd.random() < 0.8):
                    self.assertTrue(1 <= n <= MOST, n)


class AutomaticDownloadTests(EngineTestCase):
    def slow(self, size, options="", **kw):
        task = self.mgr.create_task(self.server.url(f"/file/{size}/t.bin?{options}"), **kw)
        self.mgr.add(task, "now")
        return task

    def until(self, condition, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.02)
        return False

    def test_the_default(self):
        task = self.download("/file/3000000/m.bin?seed=31")
        self.assertDownloaded(task, payload(3_000_000, seed=31))
        self.assertTrue(task.automatic)
        self.assertTrue(any("Automatic connections: starting with 4" in m for _, m in task.log_lines))
        self.assertGreaterEqual(len(task.segments), 4)

    def test_chosen_numbers_still_count(self):
        own = self.slow(3_000_000, "rate=200000&seed=32", connections=3)
        self.assertFalse(own.automatic)
        self.assertEqual(own.connection_limit(), 3)
        self.assertTrue(self.until(lambda: own.active_connections == 3))
        time.sleep(1.0)
        self.assertEqual(own.active_connections, 3)
        own.connections = 6  # changed while it downloads: up...
        self.assertTrue(self.until(lambda: own.active_connections == 6))
        own.connections = 2  # ...and down, at once
        self.assertTrue(self.until(lambda: own.active_connections == 2, 3))
        own.connections = -1
        self.assertTrue(own.automatic)
        self.settings.connections = 5
        self.assertTrue(own.automatic, "this one was set to automatic")
        own.connections = 0
        self.assertFalse(own.automatic, "this one follows the setting")
        self.assertTrue(self.until(lambda: own.active_connections == 5))
        self.mgr.pause(own)
        self.wait(own)
        own.connections = 8
        self.mgr.resume(own)
        self.wait(own, 60)
        self.assertDownloaded(own, payload(3_000_000, seed=32))

    def test_a_server_that_allows_two(self):
        task = self.download("/file/3000000/c.bin?seed=33&maxconn=2&rate=700000", timeout=60)
        self.assertDownloaded(task, payload(3_000_000, seed=33))
        self.assertTrue(any("continuing with 2" in m for _, m in task.log_lines), list(task.log_lines))
        self.assertFalse(any("Retrying" in m for _, m in task.log_lines))
        asked = [path for path, _ in self.server.seen if "/file/3000000/c.bin" in path]
        self.assertLess(len(asked), 14, "it isn't asked over and over")
        self.assertEqual(self.mgr.network.hosts["127.0.0.1"].limit, 2, "and that's remembered")
        again = self.download("/file/3000000/c2.bin?seed=34&maxconn=2&rate=1500000", timeout=60)
        self.assertDownloaded(again, payload(3_000_000, seed=34))
        self.assertFalse(any("failed" in m for _, m in again.log_lines), "the next download starts with two")

    def test_a_server_that_allows_one(self):
        task = self.download("/file/2000000/o.bin?seed=35&maxconn=1&rate=900000", timeout=60)
        self.assertDownloaded(task, payload(2_000_000, seed=35))
        self.assertFalse(any("Retrying" in m for _, m in task.log_lines), list(task.log_lines))

    def test_easing_off_when_turned_away(self):
        self.settings.retry_delay = 0.5
        self.settings.max_retries = 2
        task = self.slow(0, connections=-1)
        task.url = self.server.url("/status/503")
        self.assertTrue(self.until(lambda: task.retry_at is not None))
        self.assertEqual((task.error, task.problem, task.attempt),
                         ("The site is busy or limits downloads (503)", "busy", 1))
        self.assertEqual(task.allowed_connections(), 2)
        self.assertTrue(self.until(lambda: task.attempt == 2))
        self.assertEqual(task.allowed_connections(), 1)
        self.wait(task)
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("gave up after 2 retries", task.error)
        self.assertEqual(task.problem, "busy")

    def test_it_is_saved(self):
        self.mgr.network.speed = 12_345_678.9
        task = self.slow(3_000_000, "rate=100000", connections=-1)
        self.assertTrue(self.until(lambda: task.downloaded > 0))
        self.mgr.close()
        self.mgr = self.make_manager()
        self.assertEqual(self.mgr.network.speed, 12_345_678)
        self.assertEqual(self.mgr.tasks[0].connections, -1)
        self.assertEqual(self.mgr.network.hosts.get("127.0.0.1", Host()).refusals, 0)
        for bad in (-1, "fast", True, None, 1e30):
            import json
            self.mgr.close()
            data = json.loads(self.state.read_text(encoding="utf-8"))
            data["network_speed"] = bad
            data["tasks"] = []
            self.state.write_text(json.dumps(data), encoding="utf-8")
            self.mgr = self.make_manager()
            self.assertEqual(self.mgr.network.speed, 0.0, bad)

    def test_recommended_before_it_starts(self):
        url = self.server.url("/file/1/x.bin")
        self.settings.min_segment_kb = 1024
        self.assertEqual(self.mgr.recommended_connections(url, 500 * MB, True), UNKNOWN_SPEED)
        self.mgr.network.speed = 30 * MB
        self.assertEqual(self.mgr.recommended_connections(url, 500 * MB, True), 8)
        self.assertEqual(self.mgr.recommended_connections(url, 500 * MB, False), 1)
        self.mgr.set_global_speed_limit(MB // 2)
        self.assertEqual(self.mgr.recommended_connections(url, 500 * MB, True), 2)

    def test_steps_are_numbers_that_can_be_chosen(self):
        self.assertEqual(sorted(set(STEPS)), list(STEPS))
        self.assertEqual((STEPS[0], STEPS[-1]), (1, 32))


if __name__ == "__main__":
    unittest.main()
