// Rooms for the Longevidence sandbox: one per mission, with live process rosters.
// The feed (sandbox.py) names the rooms and sends each one's updates as JSON lines carrying the
// action the agent reported, so the animation is never guessed from the wording.
(() => {
  const receive = window.receiveFeed;
  let listed;
  window.receiveFeed = (snapshot) => {
    const list = JSON.stringify(snapshot.sandbox);
    if (snapshot.sandbox && list !== listed) {
      listed = list;
      lastFeed = undefined;
      if (jobs[activeRoom] && !snapshot.sandbox.some(([id]) => id === activeRoom)) overview = true;
      for (const id of Object.keys(jobs)) {
        delete jobs[id];
        delete rooms[id];
      }
      snapshot.sandbox.forEach(([id, title], kind) => {
        jobs[id] = [title, 'Waiting for a task.', kind % robots.length];
      });
      roomOrder.splice(0, roomOrder.indexOf('home'), ...Object.keys(jobs));
      // The sample stays under Menu → Reopen rooms.
      closedRooms.add('demo');
      roomEvents = (id, log) => {
        const [, waiting, kind] = jobs[id];
        const agent = robots[kind][0].toLowerCase();
        const events = log ? log.split('\n').map((line) => ({ ...JSON.parse(line), agent })) : [];
        if (events[0]?.action !== 'goal') events.unshift({ agent, action: 'goal', text: waiting });
        return events;
      };
    }
    receive(snapshot);
  };
})();
