// Gazebo Fortress only. A seal creates a constraint, never sets a piece pose.
#include <cmath>
#include <chrono>
#include <map>
#include <mutex>
#include <sstream>
#include <string>
#include <ignition/gazebo/System.hh>
#include <ignition/gazebo/Model.hh>
#include <ignition/gazebo/Util.hh>
#include <ignition/gazebo/components/DetachableJoint.hh>
#include <ignition/gazebo/components/Model.hh>
#include <ignition/gazebo/components/Name.hh>
#include <ignition/plugin/Register.hh>
#include <ignition/transport/Node.hh>
#include <ignition/msgs/stringmsg.pb.h>

namespace sim = ignition::gazebo;
using Msg = ignition::msgs::StringMsg;
class Suction : public sim::System, public sim::ISystemConfigure, public sim::ISystemPreUpdate {
  ignition::transport::Node transport;
  ignition::transport::Node::Publisher feedback;
  std::map<std::string, sim::Entity> pieces;
  sim::Entity wrist{sim::kNullEntity}, joint{sim::kNullEntity};
  std::mutex guard;
  std::string pending, held, answer;
  double published{-1};
  double length{}, height{};

  void Command(const Msg &msg) {
    std::lock_guard<std::mutex> lock(guard);
    pending = msg.data();
  }

 public:
  void Configure(const sim::Entity &entity, const std::shared_ptr<const sdf::Element> &sdf,
                 sim::EntityComponentManager &ecm, sim::EventManager &) override {
    length = sdf->Get<double>("tool_length");
    height = sdf->Get<double>("piece_height");
    wrist = sim::Model(entity).LinkByName(ecm, "wrist_3_link");
    feedback = transport.Advertise<Msg>("/xiangqi/scene");
    transport.Subscribe("/xiangqi/suction", &Suction::Command, this);
  }

  void PreUpdate(const sim::UpdateInfo &info, sim::EntityComponentManager &ecm) override {
    if (info.paused || wrist == sim::kNullEntity) return;
    const double now = std::chrono::duration<double>(info.simTime).count();
    if (now - published < .033) return;
    published = now;
    if (pieces.size() != 32) {
      ecm.Each<sim::components::Model, sim::components::Name>(
        [&](sim::Entity entity, const auto *, const auto *name) {
          if (name->Data().rfind("tile_", 0) == 0) {
            auto link = sim::Model(entity).LinkByName(ecm, "disc");
            if (link != sim::kNullEntity) pieces[name->Data().substr(5)] = link;
          }
          return true;
        });
    }
    std::string command;
    {
      std::lock_guard<std::mutex> lock(guard);
      command.swap(pending);
    }
    const auto pose = sim::worldPose(wrist, ecm);
    const auto down = pose.Rot().RotateVector({0, 0, 1});
    const auto tip = pose.Pos() + length * down;
    if (!command.empty()) {
      std::istringstream input(command);
      std::string serial, name;
      input >> serial >> name;
      answer = serial + " rejected";
      if (name == "off" && !held.empty()) {
        ecm.RequestRemoveEntity(joint);
        joint = sim::kNullEntity;
        held.clear();
        answer = serial + " ok";
      } else if (pieces.count(name) && held.empty()) {
        const auto target = sim::worldPose(pieces.at(name), ecm);
        const auto normal = target.Rot().RotateVector({0,0,1});
        // Compliant lip may compress 1.5 mm. Require contact at the top centre.
        const auto delta = tip - target.Pos() - (height / 2) * normal;
        if (normal.Z() > .998 && down.Z() < -.999 &&
            std::hypot(delta.X(), delta.Y()) < .002 && delta.Z() > -.0015 && delta.Z() < .00025) {
          joint = ecm.CreateEntity();
          ecm.CreateComponent(joint, sim::components::DetachableJoint({wrist, pieces.at(name), "fixed"}));
          held = name;
          answer = serial + " ok";
        }
      }
    }
    std::ostringstream os;
    os.precision(9);
    os << "{\"t\":" << now << ",\"held\":\"" << held << "\",\"ack\":\"" << answer
       << "\",\"tip\":[" << tip.X() << "," << tip.Y() << "," << tip.Z() << "],\"pieces\":{";
    bool first = true;
    for (const auto &[name, entity] : pieces) {
      const auto p = sim::worldPose(entity, ecm);
      if (!first) os << ",";
      first = false;
      os << "\"" << name << "\":[" << p.Pos().X() << "," << p.Pos().Y() << "," << p.Pos().Z()
         << "," << p.Rot().RotateVector({0,0,1}).Z() << "]";
    }
    os << "}}";
    Msg msg;
    msg.set_data(os.str());
    feedback.Publish(msg);
  }
};
IGNITION_ADD_PLUGIN(Suction, sim::System, Suction::ISystemConfigure, Suction::ISystemPreUpdate)
IGNITION_ADD_PLUGIN_ALIAS(Suction, "xiangqi::Suction")
